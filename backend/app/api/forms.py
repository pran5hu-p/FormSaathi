from io import BytesIO
import mimetypes
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict
import pypdfium2 as pdfium

from app.adapters import AcroFormAdapter, FormAdapter, ImageFormAdapter, ScannedPDFAdapter
from app.schemas.form import CanonicalFormSchema
from app.services.store import get_form_record, save_form_record, update_form_schema

router = APIRouter(prefix="/api/forms", tags=["forms"])

ALLOWED_PDF_EXTS = {".pdf"}
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg"}


class ExtractFormResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    form_id: str
    schema_data: CanonicalFormSchema
    preview_url: str


class ApproveFormRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_data: CanonicalFormSchema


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
    """Upload a PDF or image form, detect the matching adapter, and return CanonicalFormSchema."""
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
            if AcroFormAdapter.can_handle(file_bytes):
                adapter: FormAdapter = AcroFormAdapter()
            else:
                adapter = ScannedPDFAdapter()
        else:
            adapter = ImageFormAdapter()

        schema = await adapter.extract(file_bytes, filename, form_id=form_id)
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


@router.post("/{form_id}/approve")
async def approve_and_fill_form(form_id: str, payload: ApproveFormRequest) -> Response:
    """HITL Gate: consume the validated, user-approved schema and return the filled document."""
    record = get_form_record(form_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Form not found.")

    file_path = Path(record["file_path"])
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Original file is missing.")

    schema = payload.schema_data
    if schema.form_id != form_id:
        raise HTTPException(status_code=400, detail="form_id mismatch between URL and schema.")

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
