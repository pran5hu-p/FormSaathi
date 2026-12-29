"""Persistent LangGraph workflow for FormSathi Phase 1.

Nodes: vault_fill -> voice_extract -> hitl_review (interrupt gate) -> fill_output.
Supports both `AsyncSqliteSaver` (local dev) and `AsyncPostgresSaver` (Neon/Postgres).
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

from app.config import CHECKPOINT_DB_URL, is_postgres_url, normalize_psycopg_checkpoint_url
from app.schemas.form import (
    CanonicalFormSchema,
    FieldSource,
    FieldType,
    FormField,
)
from app.services.sarvam import get_sarvam_service
from app.services.store import (
    get_signature_png,
    get_user_signature_png,
    get_vault_map,
    list_user_signatures,
    upsert_vault_entries,
)

ALLOWED_MSGPACK_MODULES = [
    ("app.schemas.form", "BoundingBox"),
    ("app.schemas.form", "CanonicalFormSchema"),
    ("app.schemas.form", "FieldSource"),
    ("app.schemas.form", "FieldType"),
    ("app.schemas.form", "FormField"),
]

_saver_cm: Any | None = None
_pg_pool: Any | None = None
_compiled_workflow: Any | None = None


class FormWorkflowState(TypedDict):
    user_id: str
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
    for key, val in vault.items():
        if not val:
            continue
        key_clean = key.lower().replace("_", " ")
        if key_clean == field.target_ref.lower().replace("_", " ") or key_clean == field.label.lower():
            return val
    for key, synonyms in _VAULT_SYNONYMS.items():
        val = vault.get(key)
        if not val:
            continue
        if any(s in hay for s in synonyms):
            if key == "phone" and "emergency" in hay:
                continue
            return val
    return None


async def apply_vault_fill(user_id: str, schema: CanonicalFormSchema) -> CanonicalFormSchema:
    """Populate empty fields from `user_id`'s Profile Vault and saved DB signature."""
    vault = await get_vault_map(user_id)
    sig_bytes = await get_signature_png(user_id)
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
    updated = await apply_vault_fill(state["user_id"], state["schema"])
    return {"schema": updated}


async def voice_extract_node(state: FormWorkflowState) -> dict:
    transcript = state.get("transcript", "").strip()
    schema = state["schema"]
    if not transcript:
        missing = [
            f for f in schema.fields if f.value is None or f.confidence < 0.75
        ]
        return {"needs_followup": bool(missing)}

    sarvam = get_sarvam_service()
    vault = await get_vault_map(state["user_id"])
    user_sigs = await list_user_signatures(state["user_id"])
    sig_hints = [{"id": s["id"], "label": s["label"]} for s in user_sigs]
    result = await sarvam.extract_fields_from_text(
        transcript=transcript,
        schema=schema,
        vault_data=vault,
        detected_language=state.get("detected_language") or None,
        available_signatures=sig_hints,
    )

    if result.save_to_vault:
        await upsert_vault_entries(
            state["user_id"],
            [item.model_dump() for item in result.save_to_vault],
        )

    updates_by_id = {u.field_id: u for u in result.updates}
    new_fields: list[FormField] = []
    for field in schema.fields:
        upd = updates_by_id.get(field.id)
        if upd is not None:
            resolved_val: str | bool = upd.value
            if (
                field.type == FieldType.SIGNATURE
                and isinstance(upd.value, str)
                and upd.value.startswith("SIGNATURE_ID:")
            ):
                sig_id = upd.value.split(":", 1)[1].strip()
                found = await get_user_signature_png(state["user_id"], signature_id=sig_id)
                if found is None:
                    new_fields.append(field)
                    continue
                resolved_val = f"data:image/png;base64,{base64.b64encode(found[1]).decode('ascii')}"
            new_fields.append(
                field.model_copy(
                    update={
                        "value": resolved_val,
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
    still_missing = [
        f.label
        for f in new_fields
        if f.type != FieldType.SIGNATURE
        and (f.value is None or str(f.value).strip() == "" or f.confidence < 0.75)
    ]
    agent_reply = result.agent_reply
    if not still_missing:
        lang = (updated_schema.spoken_language or "").lower()
        agent_reply = (
            "All fields are filled! Please review and click Approve & Download."
            if lang == "en-in"
            else "Saare fields bhar gaye hain! Kripya review karke Approve & Download par click karein."
        )
    return {
        "schema": updated_schema,
        "agent_reply": agent_reply,
        "needs_followup": bool(still_missing),
    }


async def hitl_review_node(state: FormWorkflowState) -> dict:
    """Mandatory HITL interrupt gate before generating any downloadable file."""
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
    """Open `AsyncPostgresSaver` (Neon/Postgres) or `AsyncSqliteSaver` (local dev)."""
    global _saver_cm, _pg_pool, _compiled_workflow
    if _compiled_workflow is not None:
        return _compiled_workflow

    serde = JsonPlusSerializer(allowed_msgpack_modules=ALLOWED_MSGPACK_MODULES)

    if is_postgres_url(CHECKPOINT_DB_URL):
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool

        conninfo = normalize_psycopg_checkpoint_url(CHECKPOINT_DB_URL)
        _pg_pool = AsyncConnectionPool(
            conninfo=conninfo,
            max_size=10,
            open=False,
            check=AsyncConnectionPool.check_connection,  # auto-replace dead Neon SSL connections
            max_idle=120,
            max_lifetime=300,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,  # Neon connection pooler compatibility
                "row_factory": dict_row,
                "keepalives": 1,
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
            },
        )
        await _pg_pool.open()
        saver = AsyncPostgresSaver(_pg_pool, serde=serde)
        await saver.setup()
        _compiled_workflow = build_form_workflow(saver)
        return _compiled_workflow

    sqlite_path = Path(CHECKPOINT_DB_URL)
    sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    _saver_cm = AsyncSqliteSaver.from_conn_string(str(sqlite_path))
    saver = await _saver_cm.__aenter__()
    saver.serde = serde
    await saver.setup()
    _compiled_workflow = build_form_workflow(saver)
    return _compiled_workflow


async def close_form_workflow() -> None:
    """Close active LangGraph checkpointer connection/pool cleanly on shutdown."""
    global _saver_cm, _pg_pool, _compiled_workflow
    cm = _saver_cm
    pool = _pg_pool
    _saver_cm = None
    _pg_pool = None
    _compiled_workflow = None
    if cm is not None:
        await cm.__aexit__(None, None, None)
    if pool is not None:
        await pool.close()


def get_form_workflow() -> Any:
    """Return the active compiled LangGraph workflow initialized during lifespan."""
    if _compiled_workflow is None:
        raise RuntimeError(
            "FormSathi LangGraph workflow is not initialized. Ensure FastAPI lifespan ran."
        )
    return _compiled_workflow
