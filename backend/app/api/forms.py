import base64
from io import BytesIO
import mimetypes
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, Field
import pypdfium2 as pdfium

from app.adapters import AcroFormAdapter, FormAdapter, ImageFormAdapter, ScannedPDFAdapter
from app.graph.workflow import get_form_workflow
from app.schemas.form import CanonicalFormSchema, FieldSource, FieldType
from app.services.sarvam import _detect_language_mock, get_sarvam_service
from app.services.store import (
    get_cached_explanation,
    get_form_record,
    get_preferred_language,
    get_signature_png,
    save_cached_explanation,
    save_form_record,
    update_form_schema,
    upsert_vault_entries,
)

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


def _graph_config(form_id: str) -> dict:
    return {"configurable": {"thread_id": form_id}}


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


@router.post("/extract", response_model=ExtractFormResponse)
async def extract_form(file: UploadFile = File(...)) -> ExtractFormResponse:
    """Upload a PDF/image form, detect adapter, normalize schema, and auto-fill from Vault.

    Args:
        file: Multipart uploaded `.pdf`, `.jpg`, `.jpeg`, or `.png` form file.

    What it does:
        Validates extension and non-empty content, routes PDFs to `AcroFormAdapter`
        (when interactive fields exist) or `ScannedPDFAdapter`, routes images to
        `ImageFormAdapter`, runs `apply_vault_fill()`, and saves the record to SQLite.

    Returns:
        `ExtractFormResponse` containing `form_id`, `schema_data`, and `preview_url`.

    Edge cases covered:
        - Rejects unsupported file extensions (`400`) and empty uploads (`400`).
        - Wraps unexpected parse errors cleanly as `422` without leaking tracebacks.
    """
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
                "schema": raw_schema,
                "transcript": "",
                "detected_language": "",
                "agent_reply": "",
                "needs_followup": False,
                "approved": False,
            },
            config=_graph_config(form_id),
        )
        schema: CanonicalFormSchema = graph_state["schema"]
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Failed to parse form: {exc}") from exc

    save_form_record(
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
async def get_original_form(form_id: str) -> Response:
    """Stream the original uploaded PDF or image."""
    record = get_form_record(form_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Form not found.")
    file_path = Path(record["file_path"])
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Original file is missing.")
    return Response(
        content=file_path.read_bytes(),
        media_type=record["content_type"],
        headers={"Content-Disposition": f'inline; filename="{record["filename"]}"'},
    )


@router.get("/{form_id}/preview")
async def get_form_preview(
    form_id: str,
    page: int = Query(default=1, ge=1),
) -> Response:
    """Render a crisp PNG preview for exact 1:1 normalized bbox overlays.

    Args:
        form_id: UUID of the stored form record.
        page: 1-indexed page number to render (defaults to `1`).

    What it does:
        Serves uploaded image forms directly, or renders the requested PDF page to PNG
        at `scale=2.0` via `pypdfium2` so CSS bounding boxes align exactly with the page.

    Returns:
        HTTP `Response` containing `image/png` (or original image MIME type) bytes.

    Edge cases covered:
        - Returns `404` for unknown `form_id`, missing file, or out-of-range `page`.
        - Closes `pypdfium2` page and document handles after rendering.
    """
    record = get_form_record(form_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Form not found.")

    file_path = Path(record["file_path"])
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Original file is missing.")

    raw_bytes = file_path.read_bytes()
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
) -> VoiceFillResponse:
    """One-Shot Ramble Mode: Saaras v4 STT -> Sarvam 105B extraction -> Bulbul TTS reply.

    Args:
        form_id: UUID of the active form session.
        audio: Optional recorded audio clip (multipart upload).
        transcript: Optional text transcript fallback when no mic/audio is uploaded.

    What it does:
        Transcribes audio via Saaras v4 (or uses the provided text transcript), runs
        `voice_extract_node()` (adaptive Sarvam 105B extraction), synthesizes the
        mirrored-language reply with Bulbul TTS, and persists the updated schema.

    Returns:
        `VoiceFillResponse` with updated `schema_data`, `transcript`,
        `detected_language`, `agent_reply`, optional `audio_base64`, and `mock_mode`.

    Edge cases covered:
        - Returns `404` if `form_id` does not exist.
        - Returns `400` if neither audio nor non-empty transcript is supplied, or audio is empty.
        - Still succeeds with text reply if Bulbul TTS returns `None` or is in `mock_mode`.
    """
    record = get_form_record(form_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Form not found.")

    schema = CanonicalFormSchema.model_validate_json(record["schema_json"])
    sarvam = get_sarvam_service()

    if audio is not None:
        audio_bytes = await audio.read()
        if not audio_bytes:
            raise HTTPException(status_code=400, detail="Uploaded audio clip is empty.")
        spoken_text, lang_code = await sarvam.transcribe_audio(
            audio_bytes, filename=audio.filename or "voice.webm"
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
            "schema": schema,
            "transcript": spoken_text,
            "detected_language": lang_code,
            "agent_reply": "",
            "needs_followup": False,
            "approved": False,
        },
        config=_graph_config(form_id),
    )
    updated_schema: CanonicalFormSchema = result_state["schema"]
    final_lang = updated_schema.spoken_language or lang_code or "en-IN"
    agent_reply = result_state.get("agent_reply") or "Updated your form fields."

    if include_audio:
        tts_bytes = await sarvam.synthesize_speech(agent_reply, language_code=final_lang)
        audio_b64 = base64.b64encode(tts_bytes).decode("ascii") if tts_bytes else None
    else:
        audio_b64 = None

    update_form_schema(form_id, updated_schema)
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
) -> ExplainFieldResponse:
    """Explain a bureaucratic form field in plain Hinglish via Sarvam 105B.

    Args:
        form_id: UUID of the active form session.
        payload: `ExplainFieldRequest` containing `field_id`.

    What it does:
        Looks up the field inside the stored `CanonicalFormSchema` and asks
        `sarvam.explain_field()` for a 2-sentence Hinglish explanation covering what
        the term means and where to find it.

    Returns:
        `ExplainFieldResponse` with `field_id`, `explanation`, and `mock_mode`.

    Edge cases covered:
        - Returns `404` if `form_id` or `field_id` is missing.
        - Falls back to the offline Hinglish dictionary in `mock_mode` or on API error.
    """
    record = get_form_record(form_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Form not found.")

    schema = CanonicalFormSchema.model_validate_json(record["schema_json"])
    target = next((f for f in schema.fields if f.id == payload.field_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Field not found in form.")

    sarvam = get_sarvam_service()
    # Language precedence: explicit request -> last language spoken on this form -> Vault default
    target_lang = payload.language or schema.spoken_language or get_preferred_language()

    cached_text = get_cached_explanation(target.label, target_lang)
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
            save_cached_explanation(target.label, target_lang, explanation)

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
async def approve_and_fill_form(form_id: str, payload: ApproveFormRequest) -> Response:
    """HITL Gate: persist opted-in Vault fields, stamp signature, and return filled document.

    Args:
        form_id: UUID of the form session being approved.
        payload: `ApproveFormRequest` with the approved `schema_data` and optional
            `save_to_vault_field_ids` for Live Vault Learning.

    What it does:
        Verifies `form_id` matches the schema, saves any opted-in reusable fields to
        the Profile Vault, attaches the saved transparent PNG signature to empty
        `signature` fields, runs the matching adapter's `fill()`, updates SQLite, and
        streams the filled document as a download attachment.

    Returns:
        HTTP `Response` with the filled PDF or annotated image bytes and
        `Content-Disposition: attachment; filename="filled_..."`.

    Edge cases covered:
        - Returns `400` on `form_id` mismatch between URL and schema payload.
        - Returns `404` if form record or original file on disk is missing.
        - Only persists non-empty, reusable `text`/`date`/`number` fields opted in by user.
    """
    record = get_form_record(form_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Form not found.")

    file_path = Path(record["file_path"])
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Original file is missing.")

    schema = payload.schema_data
    if schema.form_id != form_id:
        raise HTTPException(status_code=400, detail="form_id mismatch between URL and schema.")

    # Live Vault Learning: persist ANY non-signature field the user opted to save
    save_ids = set(payload.save_to_vault_field_ids)
    if save_ids:
        entries_to_save = []
        for field in schema.fields:
            if (
                field.id in save_ids
                and field.type != FieldType.SIGNATURE
                and field.value is not None
                and str(field.value).strip() != ""
            ):
                entries_to_save.append(
                    {
                        "key": field.target_ref.lower().replace(" ", "_"),
                        "label": field.label,
                        "value": str(field.value).strip(),
                    }
                )
        if entries_to_save:
            upsert_vault_entries(entries_to_save)

    # Stamp saved signature PNG if any signature field is empty and vault has one
    sig_bytes = get_signature_png()
    if sig_bytes:
        sig_data_url = f"data:image/png;base64,{base64.b64encode(sig_bytes).decode('ascii')}"
        patched_fields = []
        for field in schema.fields:
            if field.type == FieldType.SIGNATURE and not field.value:
                patched_fields.append(
                    field.model_copy(
                        update={
                            "value": sig_data_url,
                            "source": FieldSource.VAULT,
                            "confidence": 1.0,
                        }
                    )
                )
            else:
                patched_fields.append(field)
        schema = schema.model_copy(update={"fields": patched_fields})

    # Resume the paused LangGraph HITL interrupt() gate with the approved schema
    config = _graph_config(form_id)
    workflow = get_form_workflow()
    snapshot = await workflow.aget_state(config)
    if snapshot.next:
        resumed_state = await workflow.ainvoke(
            Command(resume=schema),
            config=config,
        )
        schema = resumed_state["schema"]

    adapter = _select_adapter(record["source_type"])
    try:
        filled_bytes = await adapter.fill(file_path.read_bytes(), schema)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to fill form: {exc}") from exc

    update_form_schema(form_id, schema)

    orig_path = Path(record["filename"])
    out_filename = f"filled_{orig_path.stem}{orig_path.suffix}"
    return Response(
        content=filled_bytes,
        media_type=record["content_type"],
        headers={"Content-Disposition": f'attachment; filename="{out_filename}"'},
    )
