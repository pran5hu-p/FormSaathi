"""User-scoped form extraction, preview, voice/ramble, explain, and HITL approve routes."""

from __future__ import annotations

import base64
from io import BytesIO
import logging
import mimetypes
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, Field
import pypdfium2 as pdfium

from app.adapters import AcroFormAdapter, FormAdapter, ImageFormAdapter, ScannedPDFAdapter
from app.config import MAX_UPLOAD_BYTES, MAX_UPLOAD_MB
from app.graph.workflow import get_form_workflow
from app.schemas.form import CanonicalFormSchema, FieldSource, FieldType
from app.services.auth import get_current_user
from app.services.db import User
from app.services.sarvam import _detect_language_mock, get_sarvam_service
from app.services.store import (
    delete_form_record,
    get_cached_explanation,
    get_form_record,
    get_preferred_language,
    get_signature_png,
    list_user_forms,
    save_cached_explanation,
    save_form_record,
    update_form_schema,
    upsert_vault_entries,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/forms", tags=["forms"])

ALLOWED_PDF_EXTS = {".pdf"}
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg"}


class ExtractFormResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    form_id: str
    schema_data: CanonicalFormSchema
    preview_url: str


class VoiceFillResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_data: CanonicalFormSchema
    transcript: str
    detected_language: str
    agent_reply: str
    audio_base64: str | None = None
    mock_mode: bool = False


class ExplainFieldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_id: str = Field(..., min_length=1)
    with_audio: bool = False
    language: str | None = None


class ExplainFieldResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_id: str
    explanation: str
    language_code: str = "hinglish"
    audio_base64: str | None = None
    mock_mode: bool = False
    cached: bool = False


class ApproveFormRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_data: CanonicalFormSchema
    save_to_vault_field_ids: list[str] = Field(default_factory=list)


class FormSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    form_id: str
    title: str
    original_filename: str
    source_type: str
    status: str
    filled_count: int
    total_count: int
    created_at: str


class FormListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    forms: list[FormSummary]


def _graph_config(user_id: str, form_id: str) -> dict:
    """Namespace LangGraph thread IDs strictly per user."""
    return {"configurable": {"thread_id": f"{user_id}:{form_id}"}}


def _select_adapter(source_type: str) -> FormAdapter:
    if source_type == "acroform":
        return AcroFormAdapter()
    if source_type == "scanned_pdf":
        return ScannedPDFAdapter()
    if source_type == "image":
        return ImageFormAdapter()
    raise HTTPException(status_code=400, detail=f"Unsupported source_type: {source_type}")


def _guess_content_type(filename: str, fallback: str | None) -> str:
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        return "application/pdf"
    if ext in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if ext == ".png":
        return "image/png"
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or fallback or "application/octet-stream"


async def _get_owned_form(form_id: str, user_id: str, include_bytes: bool = True) -> dict:
    record = await get_form_record(form_id, include_bytes=include_bytes)
    if record is None:
        raise HTTPException(status_code=404, detail="Form not found.")
    if record["user_id"] != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this form.",
        )
    return record


async def _render_filled_bytes(record: dict, schema: CanonicalFormSchema, sig_bytes: bytes | None) -> bytes:
    raw_bytes: bytes | None = record.get("file_bytes")
    if not raw_bytes:
        raise HTTPException(status_code=404, detail="Stored form file is missing.")
    adapter = _select_adapter(record["source_type"])
    if isinstance(adapter, AcroFormAdapter):
        return await adapter.fill(raw_bytes, schema, signature_bytes=sig_bytes)
    return await adapter.fill(raw_bytes, schema)


@router.get("", response_model=FormListResponse)
async def list_forms(
    current_user: User = Depends(get_current_user),
) -> FormListResponse:
    """List the logged-in user's saved forms (metadata only, newest first)."""
    items = await list_user_forms(current_user.id)
    return FormListResponse(forms=[FormSummary(**item) for item in items])


@router.get("/{form_id}", response_model=ExtractFormResponse)
async def get_form_detail(
    form_id: str,
    current_user: User = Depends(get_current_user),
) -> ExtractFormResponse:
    """Load one saved form so the user can reopen or resume editing it."""
    record = await _get_owned_form(form_id, current_user.id, include_bytes=False)
    schema = CanonicalFormSchema.model_validate_json(record["schema_json"])
    return ExtractFormResponse(
        form_id=form_id,
        schema_data=schema,
        preview_url=f"/api/forms/{form_id}/preview?page=1",
    )


@router.get("/{form_id}/download")
async def download_saved_form(
    form_id: str,
    current_user: User = Depends(get_current_user),
) -> Response:
    """Regenerate and download a filled form directly from DB `file_bytes` + `schema_json`."""
    record = await _get_owned_form(form_id, current_user.id, include_bytes=True)
    schema = CanonicalFormSchema.model_validate_json(record["schema_json"])
    sig_bytes = await get_signature_png(current_user.id)
    try:
        filled_bytes = await _render_filled_bytes(record, schema, sig_bytes)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to regenerate form: {exc}") from exc

    orig_path = Path(record["filename"])
    out_filename = f"filled_{orig_path.stem}{orig_path.suffix}"
    return Response(
        content=filled_bytes,
        media_type=record["content_type"],
        headers={"Content-Disposition": f'attachment; filename="{out_filename}"'},
    )


@router.delete("/{form_id}")
async def delete_form(
    form_id: str,
    current_user: User = Depends(get_current_user),
) -> dict[str, str]:
    """Delete one form row owned by the logged-in user (frees DB storage)."""
    await _get_owned_form(form_id, current_user.id, include_bytes=False)
    await delete_form_record(current_user.id, form_id)
    return {"status": "deleted"}


@router.post("/extract", response_model=ExtractFormResponse)
async def extract_form(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
) -> ExtractFormResponse:
    """Upload a PDF/image form, normalize schema, auto-fill from user's Vault, pause at HITL."""
    filename = file.filename or "uploaded_form"
    ext = Path(filename).suffix.lower()

    if ext not in ALLOWED_PDF_EXTS and ext not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(
            status_code=400,
            detail="Only PDF (.pdf) and image (.jpg, .jpeg, .png) forms are supported in Phase 1.",
        )

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File exceeds the {MAX_UPLOAD_MB} MB upload limit.",
        )

    form_id = str(uuid4())
    content_type = _guess_content_type(filename, file.content_type)

    try:
        if ext in ALLOWED_PDF_EXTS:
            adapter: FormAdapter = (
                AcroFormAdapter()
                if AcroFormAdapter.can_handle(file_bytes)
                else ScannedPDFAdapter()
            )
        else:
            adapter = ImageFormAdapter()

        raw_schema = await adapter.extract(file_bytes, filename, form_id=form_id)
        graph_state = await get_form_workflow().ainvoke(
            {
                "user_id": current_user.id,
                "schema": raw_schema,
                "transcript": "",
                "detected_language": "",
                "agent_reply": "",
                "needs_followup": False,
                "approved": False,
            },
            config=_graph_config(current_user.id, form_id),
        )
        schema: CanonicalFormSchema = graph_state["schema"]
    except Exception as exc:
        logger.exception("extract_form failed for %s: %s", filename, exc)
        raise HTTPException(status_code=422, detail=f"Failed to parse form: {exc}") from exc

    await save_form_record(
        user_id=current_user.id,
        form_id=form_id,
        filename=filename,
        content_type=content_type,
        file_bytes=file_bytes,
        schema=schema,
    )

    return ExtractFormResponse(
        form_id=form_id,
        schema_data=schema,
        preview_url=f"/api/forms/{form_id}/preview?page=1",
    )


@router.get("/{form_id}/original")
async def get_original_form(
    form_id: str,
    current_user: User = Depends(get_current_user),
) -> Response:
    """Stream the original uploaded PDF or image from the DB (owner only)."""
    record = await _get_owned_form(form_id, current_user.id, include_bytes=True)
    raw_bytes: bytes | None = record.get("file_bytes")
    if not raw_bytes:
        raise HTTPException(status_code=404, detail="Original file is missing.")
    return Response(
        content=raw_bytes,
        media_type=record["content_type"],
        headers={"Content-Disposition": f'inline; filename="{record["filename"]}"'},
    )


@router.get("/{form_id}/preview")
async def get_form_preview(
    form_id: str,
    page: int = Query(default=1, ge=1),
    current_user: User = Depends(get_current_user),
) -> Response:
    """Render a crisp PNG preview for exact 1:1 normalized bbox overlays (owner only)."""
    record = await _get_owned_form(form_id, current_user.id, include_bytes=True)
    raw_bytes: bytes | None = record.get("file_bytes")
    if not raw_bytes:
        raise HTTPException(status_code=404, detail="Original file is missing.")
    if record["content_type"] != "application/pdf":
        return Response(content=raw_bytes, media_type=record["content_type"])

    try:
        doc = pdfium.PdfDocument(raw_bytes)
        if page > len(doc):
            raise HTTPException(status_code=404, detail=f"Page {page} out of range.")
        pdf_page = doc[page - 1]
        bitmap = pdf_page.render(scale=2.0)
        pil_image = bitmap.to_pil()
        buf = BytesIO()
        pil_image.save(buf, format="PNG")
        pdf_page.close()
        doc.close()
        return Response(content=buf.getvalue(), media_type="image/png")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Preview render failed: {exc}") from exc


@router.post("/{form_id}/voice", response_model=VoiceFillResponse)
async def voice_fill_form(
    form_id: str,
    audio: UploadFile | None = File(default=None),
    transcript: str | None = Form(default=None),
    include_audio: bool = Form(default=True),
    current_user: User = Depends(get_current_user),
) -> VoiceFillResponse:
    """One-Shot Ramble Mode: Saaras v4 STT -> Sarvam 105B -> Bulbul TTS (owner only)."""
    record = await _get_owned_form(form_id, current_user.id, include_bytes=False)
    schema = CanonicalFormSchema.model_validate_json(record["schema_json"])
    sarvam = get_sarvam_service()

    if audio is not None:
        audio_bytes = await audio.read()
        if not audio_bytes:
            raise HTTPException(status_code=400, detail="Uploaded audio clip is empty.")
        try:
            spoken_text, lang_code = await sarvam.transcribe_audio(
                audio_bytes, filename=audio.filename or "voice.webm"
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not spoken_text.strip():
            raise HTTPException(
                status_code=422,
                detail="Didn't catch any speech. Please try speaking again.",
            )
    elif transcript and transcript.strip():
        spoken_text = transcript.strip()
        lang_code = _detect_language_mock(spoken_text)
    else:
        raise HTTPException(
            status_code=400,
            detail="Provide either an audio file or a text transcript.",
        )

    result_state = await get_form_workflow().ainvoke(
        {
            "user_id": current_user.id,
            "schema": schema,
            "transcript": spoken_text,
            "detected_language": lang_code,
            "agent_reply": "",
            "needs_followup": False,
            "approved": False,
        },
        config=_graph_config(current_user.id, form_id),
    )
    updated_schema: CanonicalFormSchema = result_state["schema"]
    final_lang = updated_schema.spoken_language or lang_code or "en-IN"
    agent_reply = result_state.get("agent_reply") or "Updated your form fields."
    voice_updates = [
        (f.label, f.value, f.confidence)
        for f in updated_schema.fields
        if f.source == FieldSource.VOICE
    ]
    print(
        f"[VOICE DEBUG] INPUT={spoken_text!r} LANG={final_lang} "
        f"UPDATES={voice_updates} REPLY={agent_reply!r}",
        flush=True,
    )

    if include_audio:
        tts_bytes = await sarvam.synthesize_speech(agent_reply, language_code=final_lang)
        audio_b64 = base64.b64encode(tts_bytes).decode("ascii") if tts_bytes else None
    else:
        audio_b64 = None

    await update_form_schema(current_user.id, form_id, updated_schema)
    return VoiceFillResponse(
        schema_data=updated_schema,
        transcript=spoken_text,
        detected_language=final_lang,
        agent_reply=agent_reply,
        audio_base64=audio_b64,
        mock_mode=sarvam.mock_mode,
    )


@router.post("/{form_id}/explain-field", response_model=ExplainFieldResponse)
async def explain_form_field(
    form_id: str,
    payload: ExplainFieldRequest,
    current_user: User = Depends(get_current_user),
) -> ExplainFieldResponse:
    """Explain a bureaucratic form field using global cache + Sarvam 105B (owner only)."""
    record = await _get_owned_form(form_id, current_user.id, include_bytes=False)
    schema = CanonicalFormSchema.model_validate_json(record["schema_json"])
    target = next((f for f in schema.fields if f.id == payload.field_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Field not found in form.")

    sarvam = get_sarvam_service()
    target_lang = (
        payload.language
        or schema.spoken_language
        or await get_preferred_language(current_user.id)
    )

    cached_text = await get_cached_explanation(target.label, target_lang)
    if cached_text is not None:
        explanation = cached_text
        is_cached = True
    else:
        explanation, used_fallback = await sarvam.explain_field_with_meta(
            field_label=target.label,
            field_type=target.type.value,
            context_hint=schema.title,
            language_code=target_lang,
        )
        is_cached = False
        if not used_fallback and not sarvam.mock_mode:
            await save_cached_explanation(target.label, target_lang, explanation)

    audio_b64: str | None = None
    if payload.with_audio:
        tts_bytes = await sarvam.synthesize_speech(explanation, language_code=target_lang)
        audio_b64 = base64.b64encode(tts_bytes).decode("ascii") if tts_bytes else None

    return ExplainFieldResponse(
        field_id=target.id,
        explanation=explanation,
        language_code=target_lang,
        audio_base64=audio_b64,
        mock_mode=sarvam.mock_mode,
        cached=is_cached,
    )


@router.post("/{form_id}/approve")
async def approve_and_fill_form(
    form_id: str,
    payload: ApproveFormRequest,
    current_user: User = Depends(get_current_user),
) -> Response:
    """HITL Gate: save opted-in Vault entries, stamp user's signature, resume graph, return file."""
    record = await _get_owned_form(form_id, current_user.id, include_bytes=True)
    if not record.get("file_bytes"):
        raise HTTPException(status_code=404, detail="Original file is missing.")

    schema = payload.schema_data
    if schema.form_id != form_id:
        raise HTTPException(status_code=400, detail="form_id mismatch between URL and schema.")

    save_ids = set(payload.save_to_vault_field_ids)
    if save_ids:
        entries_to_save = [
            {
                "key": field.target_ref.lower().replace(" ", "_"),
                "label": field.label,
                "value": str(field.value).strip(),
            }
            for field in schema.fields
            if (
                field.id in save_ids
                and field.type != FieldType.SIGNATURE
                and field.value is not None
                and str(field.value).strip() != ""
            )
        ]
        if entries_to_save:
            await upsert_vault_entries(current_user.id, entries_to_save)

    sig_bytes = await get_signature_png(current_user.id)
    has_explicit_sig = any(
        f.type == FieldType.SIGNATURE
        and isinstance(f.value, str)
        and f.value.startswith("data:image/")
        for f in schema.fields
    )
    if sig_bytes and not has_explicit_sig:
        sig_data_url = f"data:image/png;base64,{base64.b64encode(sig_bytes).decode('ascii')}"
        patched_fields = [
            field.model_copy(
                update={
                    "value": sig_data_url,
                    "source": FieldSource.VAULT,
                    "confidence": 1.0,
                }
            )
            if field.type == FieldType.SIGNATURE and not field.value
            else field
            for field in schema.fields
        ]
        schema = schema.model_copy(update={"fields": patched_fields})

    config = _graph_config(current_user.id, form_id)
    workflow = get_form_workflow()
    snapshot = await workflow.aget_state(config)
    if snapshot.next:
        resumed_state = await workflow.ainvoke(
            Command(resume=schema),
            config=config,
        )
        schema = resumed_state["schema"]

    try:
        filled_bytes = await _render_filled_bytes(record, schema, sig_bytes)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to fill form: {exc}") from exc

    await update_form_schema(current_user.id, form_id, schema, status="approved")

    orig_path = Path(record["filename"])
    out_filename = f"filled_{orig_path.stem}{orig_path.suffix}"
    return Response(
        content=filled_bytes,
        media_type=record["content_type"],
        headers={"Content-Disposition": f'attachment; filename="{out_filename}"'},
    )
