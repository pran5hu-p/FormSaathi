import base64
from io import BytesIO
import mimetypes
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
import pypdfium2 as pdfium

from app.adapters import AcroFormAdapter, FormAdapter, ImageFormAdapter, ScannedPDFAdapter
from app.graph.workflow import apply_vault_fill, voice_extract_node
from app.schemas.form import CanonicalFormSchema, FieldSource, FieldType
from app.services.sarvam import get_sarvam_service
from app.services.store import (
    get_form_record,
    get_signature_png,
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


class ExplainFieldResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_id: str
    explanation: str
    mock_mode: bool = False


class ApproveFormRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_data: CanonicalFormSchema
    save_to_vault_field_ids: list[str] = Field(default_factory=list)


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
    """Upload a PDF/image form, detect adapter, normalize schema, and auto-fill from Vault."""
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
        schema = apply_vault_fill(raw_schema)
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
    """Render a crisp PNG preview for exact 1:1 normalized bbox overlays."""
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
) -> VoiceFillResponse:
    """One-Shot Ramble Mode: Saaras v4 STT -> Sarvam 105B extraction -> Bulbul TTS reply."""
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
        lang_code = ""
    else:
        raise HTTPException(
            status_code=400,
            detail="Provide either an audio file or a text transcript.",
        )

    result_state = await voice_extract_node(
        {
            "schema": schema,
            "transcript": spoken_text,
            "detected_language": lang_code,
            "agent_reply": "",
            "needs_followup": False,
            "approved": False,
        }
    )
    updated_schema: CanonicalFormSchema = result_state["schema"]
    final_lang = updated_schema.spoken_language or lang_code or "en-IN"
    agent_reply = result_state.get("agent_reply") or "Updated your form fields."

    tts_bytes = await sarvam.synthesize_speech(agent_reply, language_code=final_lang)
    audio_b64 = base64.b64encode(tts_bytes).decode("ascii") if tts_bytes else None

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
    """Explain a bureaucratic form field in plain Hinglish via Sarvam 105B."""
    record = get_form_record(form_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Form not found.")

    schema = CanonicalFormSchema.model_validate_json(record["schema_json"])
    target = next((f for f in schema.fields if f.id == payload.field_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Field not found in form.")

    sarvam = get_sarvam_service()
    explanation = await sarvam.explain_field(
        field_label=target.label,
        field_type=target.type.value,
        context_hint=schema.title,
    )
    return ExplainFieldResponse(
        field_id=target.id,
        explanation=explanation,
        mock_mode=sarvam.mock_mode,
    )


@router.post("/{form_id}/approve")
async def approve_and_fill_form(form_id: str, payload: ApproveFormRequest) -> Response:
    """HITL Gate: persist opted-in Vault fields, stamp signature, and return filled document."""
    record = get_form_record(form_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Form not found.")

    file_path = Path(record["file_path"])
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Original file is missing.")

    schema = payload.schema_data
    if schema.form_id != form_id:
        raise HTTPException(status_code=400, detail="form_id mismatch between URL and schema.")

    # Live Vault Learning: persist reusable fields user opted to save
    save_ids = set(payload.save_to_vault_field_ids)
    if save_ids:
        entries_to_save = []
        for field in schema.fields:
            if (
                field.id in save_ids
                and field.is_reusable
                and field.type in {FieldType.TEXT, FieldType.DATE, FieldType.NUMBER}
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
