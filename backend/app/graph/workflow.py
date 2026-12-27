"""Minimal LangGraph workflow for FormSathi Phase 1.

Nodes: vault_fill -> voice_extract -> hitl_review (interrupt gate) -> fill_output.
LangGraph operates strictly on CanonicalFormSchema — never raw PDF/image bytes.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.schemas.form import (
    BoundingBox,
    CanonicalFormSchema,
    FieldSource,
    FieldType,
    FormField,
)
from app.services.sarvam import get_sarvam_service
from app.services.store import get_signature_png, get_vault_map

BACKEND_ROOT = Path(__file__).resolve().parents[2]
CHECKPOINT_DB_PATH = BACKEND_ROOT / "data" / "langgraph_checkpoints.sqlite"

ALLOWED_MSGPACK_MODULES = [
    ("app.schemas.form", "BoundingBox"),
    ("app.schemas.form", "CanonicalFormSchema"),
    ("app.schemas.form", "FieldSource"),
    ("app.schemas.form", "FieldType"),
    ("app.schemas.form", "FormField"),
]

_saver_cm: Any | None = None
_compiled_workflow: Any | None = None


class FormWorkflowState(TypedDict):
    schema: CanonicalFormSchema
    transcript: str
    detected_language: str
    agent_reply: str
    needs_followup: bool
    approved: bool


_VAULT_SYNONYMS: dict[str, tuple[str, ...]] = {
    "full_name": ("full name", "full_name", "applicant name", "student name", "name"),
    "roll_number": ("roll number", "roll_number", "roll no", "roll"),
    "email": ("email", "e-mail"),
    "phone": ("phone", "mobile", "contact number", "contact"),
    "emergency_contact": ("emergency contact", "emergency_contact", "emergency"),
    "blood_group": ("blood group", "blood_group", "blood"),
    "hostel_room": ("hostel room", "hostel_room", "hostel", "room no"),
    "address": ("residential address", "address"),
    "dob": ("date of birth", "dob"),
}


def _match_vault_value(field: FormField, vault: dict[str, str]) -> str | None:
    hay = f"{field.target_ref} {field.label}".lower().replace("_", " ")
    # Exact key match first
    for key, val in vault.items():
        if not val:
            continue
        key_clean = key.lower().replace("_", " ")
        if key_clean == field.target_ref.lower().replace("_", " ") or key_clean == field.label.lower():
            return val
    # Synonym match
    for key, synonyms in _VAULT_SYNONYMS.items():
        val = vault.get(key)
        if not val:
            continue
        if any(s in hay for s in synonyms):
            # Avoid filling Emergency Contact with regular phone unless exact match
            if key == "phone" and "emergency" in hay:
                continue
            return val
    return None


def apply_vault_fill(schema: CanonicalFormSchema) -> CanonicalFormSchema:
    """Populate empty fields from the Profile Vault and attach any saved signature.

    Args:
        schema: Extracted `CanonicalFormSchema` prior to user review.

    What it does:
        Loads Profile Vault entries and the saved `signature.png` (if present). For
        empty fields, attaches the signature data URL to `SIGNATURE` fields and matches
        exact keys or synonyms (`_VAULT_SYNONYMS`) for `TEXT`/`DATE`/`NUMBER` fields.

    Returns:
        Updated copy of `CanonicalFormSchema` with matched fields marked `source="vault"`
        and high confidence (`0.96` / `1.0`).

    Edge cases covered:
        - Preserves any field that already has a non-empty value.
        - Avoids filling `Emergency Contact` with regular `phone` unless key matches exactly.
        - Uses `model_copy` so the input schema is never mutated in place.
    """
    vault = get_vault_map()
    sig_bytes = get_signature_png()
    sig_data_url = (
        f"data:image/png;base64,{base64.b64encode(sig_bytes).decode('ascii')}"
        if sig_bytes
        else None
    )

    updated_fields: list[FormField] = []
    for field in schema.fields:
        if field.value is not None and field.value != "":
            updated_fields.append(field)
            continue

        if field.type == FieldType.SIGNATURE and sig_data_url:
            updated_fields.append(
                field.model_copy(
                    update={
                        "value": sig_data_url,
                        "confidence": 1.0,
                        "source": FieldSource.VAULT,
                    }
                )
            )
            continue

        if field.type in {FieldType.TEXT, FieldType.DATE, FieldType.NUMBER}:
            matched = _match_vault_value(field, vault)
            if matched:
                updated_fields.append(
                    field.model_copy(
                        update={
                            "value": matched,
                            "confidence": 0.96,
                            "source": FieldSource.VAULT,
                        }
                    )
                )
                continue

        updated_fields.append(field)

    return schema.model_copy(update={"fields": updated_fields})


async def vault_fill_node(state: FormWorkflowState) -> dict:
    updated = apply_vault_fill(state["schema"])
    return {"schema": updated}


async def voice_extract_node(state: FormWorkflowState) -> dict:
    """LangGraph node that extracts multiple fields from a transcript via Sarvam 105B.

    Args:
        state: Typed `FormWorkflowState` containing `schema`, `transcript`, and
            `detected_language`.

    What it does:
        Skips LLM calls when `transcript` is empty (only computes `needs_followup`
        for missing or low-confidence `< 0.75` fields). Otherwise invokes
        `sarvam.extract_fields_from_text()` and applies updates to `CanonicalFormSchema`.

    Returns:
        Partial state dict with updated `schema`, `agent_reply`, and `needs_followup`.

    Edge cases covered:
        - Empty/whitespace transcripts do not waste an LLM call.
        - Preserves `spoken_language` on the schema for regional TTS mirroring.
        - Marks every extracted field with `source=FieldSource.VOICE` and `source_snippet`.
    """
    transcript = state.get("transcript", "").strip()
    schema = state["schema"]
    if not transcript:
        missing = [
            f for f in schema.fields if f.value is None or f.confidence < 0.75
        ]
        return {"needs_followup": bool(missing)}

    sarvam = get_sarvam_service()
    vault = get_vault_map()
    result = await sarvam.extract_fields_from_text(
        transcript=transcript,
        schema=schema,
        vault_data=vault,
        detected_language=state.get("detected_language") or None,
    )

    updates_by_id = {u.field_id: u for u in result.updates}
    new_fields: list[FormField] = []
    for field in schema.fields:
        upd = updates_by_id.get(field.id)
        if upd is not None:
            new_fields.append(
                field.model_copy(
                    update={
                        "value": upd.value,
                        "confidence": upd.confidence,
                        "source": FieldSource.VOICE,
                        "source_snippet": upd.source_snippet,
                    }
                )
            )
        else:
            new_fields.append(field)

    updated_schema = schema.model_copy(
        update={
            "fields": new_fields,
            "spoken_language": state.get("detected_language") or schema.spoken_language,
        }
    )
    return {
        "schema": updated_schema,
        "agent_reply": result.agent_reply,
        "needs_followup": result.needs_followup,
    }


async def hitl_review_node(state: FormWorkflowState) -> dict:
    """Mandatory HITL interrupt gate before generating any downloadable file.

    Args:
        state: Typed `FormWorkflowState` holding the current `CanonicalFormSchema`.

    What it does:
        Calls LangGraph `interrupt(...)` to pause execution until the user explicitly
        reviews and approves the form in the UI. When resumed via
        `Command(resume=approved_schema)`, stores the approved schema into state.

    Returns:
        Partial state dict with `approved` and (when provided) the approved `schema`.

    Edge cases covered:
        - Accepts `CanonicalFormSchema`, a schema dict, or a boolean resume payload.
        - Guarantees no file is ever auto-exported without explicit approval.
    """
    resumed = interrupt(
        {
            "form_id": state["schema"].form_id,
            "message": "Please review and approve all fields before downloading.",
        }
    )
    if isinstance(resumed, CanonicalFormSchema):
        return {"schema": resumed, "approved": True}
    if isinstance(resumed, dict):
        return {"schema": CanonicalFormSchema.model_validate(resumed), "approved": True}
    return {"approved": bool(resumed)}


async def fill_output_node(state: FormWorkflowState) -> dict:
    return {"approved": state.get("approved", True)}


def build_form_workflow(checkpointer: Any):
    """Compile the FormSathi LangGraph StateGraph with the supplied checkpointer."""
    graph = StateGraph(FormWorkflowState)
    graph.add_node("vault_fill", vault_fill_node)
    graph.add_node("voice_extract", voice_extract_node)
    graph.add_node("hitl_review", hitl_review_node)
    graph.add_node("fill_output", fill_output_node)

    graph.add_edge(START, "vault_fill")
    graph.add_edge("vault_fill", "voice_extract")
    graph.add_edge("voice_extract", "hitl_review")
    graph.add_edge("hitl_review", "fill_output")
    graph.add_edge("fill_output", END)

    return graph.compile(checkpointer=checkpointer)


async def init_form_workflow() -> Any:
    """Open AsyncSqliteSaver checkpoint DB and compile the workflow (FastAPI startup)."""
    global _saver_cm, _compiled_workflow
    if _compiled_workflow is not None:
        return _compiled_workflow

    CHECKPOINT_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    _saver_cm = AsyncSqliteSaver.from_conn_string(str(CHECKPOINT_DB_PATH))
    saver = await _saver_cm.__aenter__()
    saver.serde = JsonPlusSerializer(allowed_msgpack_modules=ALLOWED_MSGPACK_MODULES)
    await saver.setup()
    _compiled_workflow = build_form_workflow(saver)
    return _compiled_workflow


async def close_form_workflow() -> None:
    """Close AsyncSqliteSaver connection cleanly (FastAPI shutdown)."""
    global _saver_cm, _compiled_workflow
    cm = _saver_cm
    _saver_cm = None
    _compiled_workflow = None
    if cm is not None:
        await cm.__aexit__(None, None, None)


def get_form_workflow() -> Any:
    """Return the active compiled LangGraph workflow initialized during lifespan."""
    if _compiled_workflow is None:
        raise RuntimeError(
            "FormSathi LangGraph workflow is not initialized. Ensure FastAPI lifespan ran."
        )
    return _compiled_workflow
