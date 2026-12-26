import base64
from io import BytesIO
from pathlib import Path
import re
from uuid import uuid4

from pypdf import PdfReader, PdfWriter
import pypdfium2 as pdfium
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.adapters.base import FormAdapter
from app.schemas.form import (
    BoundingBox,
    CanonicalFormSchema,
    FieldSource,
    FieldType,
    FormField,
)
from app.services.sarvam import get_sarvam_service


def _humanize_title(filename: str) -> str:
    stem = Path(filename).stem.replace("_", " ").replace("-", " ").strip()
    stem = re.sub(r"\s+", " ", stem)
    return stem.title() if stem else "Scanned PDF Form"


def _decode_signature_bytes(value: str) -> bytes | None:
    if not value.startswith("data:image/"):
        return None
    try:
        _, b64 = value.split(",", 1)
        return base64.b64decode(b64)
    except Exception:
        return None


def _sample_scanned_fields() -> list[FormField]:
    # TODO: replace with Sarvam Vision in Step 3
    return [
        FormField(
            id="scan_full_name",
            label="Applicant Full Name",
            type=FieldType.TEXT,
            required=True,
            target_ref="scan_full_name",
            bbox=BoundingBox(x1=0.28, y1=0.18, x2=0.86, y2=0.22, page=1),
            value=None,
            confidence=0.0,
            source=FieldSource.MISSING,
            is_reusable=True,
        ),
        FormField(
            id="scan_dob",
            label="Date of Birth",
            type=FieldType.DATE,
            required=True,
            target_ref="scan_dob",
            bbox=BoundingBox(x1=0.28, y1=0.26, x2=0.56, y2=0.30, page=1),
            value=None,
            confidence=0.0,
            source=FieldSource.MISSING,
            is_reusable=True,
        ),
        FormField(
            id="scan_phone",
            label="Contact Number",
            type=FieldType.NUMBER,
            required=True,
            target_ref="scan_phone",
            bbox=BoundingBox(x1=0.28, y1=0.34, x2=0.60, y2=0.38, page=1),
            value=None,
            confidence=0.0,
            source=FieldSource.MISSING,
            is_reusable=True,
        ),
        FormField(
            id="scan_declaration",
            label="Confirm Accuracy",
            type=FieldType.CHECKBOX,
            required=True,
            target_ref="scan_declaration",
            bbox=BoundingBox(x1=0.10, y1=0.52, x2=0.135, y2=0.555, page=1),
            value=None,
            confidence=0.0,
            source=FieldSource.MISSING,
            is_reusable=False,
        ),
        FormField(
            id="scan_signature",
            label="Signature",
            type=FieldType.SIGNATURE,
            required=True,
            target_ref="scan_signature",
            bbox=BoundingBox(x1=0.58, y1=0.76, x2=0.88, y2=0.85, page=1),
            value=None,
            confidence=0.0,
            source=FieldSource.MISSING,
            is_reusable=True,
        ),
    ]


class ScannedPDFAdapter(FormAdapter):
    """Adapter for flat/scanned PDFs (Sarvam Vision stub + reportlab/pypdf overlay)."""

    async def extract(
        self,
        file_bytes: bytes,
        filename: str,
        form_id: str | None = None,
    ) -> CanonicalFormSchema:
        reader = PdfReader(BytesIO(file_bytes))
        page_count = max(1, len(reader.pages))
        sarvam = get_sarvam_service()
        detected_fields: list[FormField] = []

        if not sarvam.mock_mode:
            doc = pdfium.PdfDocument(file_bytes)
            try:
                for page_idx in range(len(doc)):
                    pdf_page = doc[page_idx]
                    bitmap = pdf_page.render(scale=2.0)
                    pil_image = bitmap.to_pil()
                    buf = BytesIO()
                    pil_image.save(buf, format="PNG")
                    pdf_page.close()
                    detected_fields.extend(
                        await sarvam.parse_form_image(buf.getvalue(), page=page_idx + 1)
                    )
            finally:
                doc.close()

        fields = detected_fields if detected_fields else _sample_scanned_fields()
        return CanonicalFormSchema(
            form_id=form_id or str(uuid4()),
            title=_humanize_title(filename),
            source_type="scanned_pdf",
            original_filename=filename,
            page_count=page_count,
            fields=fields,
        )

    async def fill(
        self,
        file_bytes: bytes,
        schema: CanonicalFormSchema,
    ) -> bytes:
        writer = PdfWriter(clone_from=BytesIO(file_bytes))

        fields_by_page: dict[int, list[FormField]] = {}
        for field in schema.fields:
            if field.bbox is None or field.value is None or field.value == "":
                continue
            fields_by_page.setdefault(field.bbox.page, []).append(field)

        for page_num, page in enumerate(writer.pages, start=1):
            page_fields = fields_by_page.get(page_num, [])
            if page_fields:
                pw = float(page.mediabox.width)
                ph = float(page.mediabox.height)
                overlay_buf = BytesIO()
                c = canvas.Canvas(overlay_buf, pagesize=(pw, ph))

                for field in page_fields:
                    assert field.bbox is not None
                    x1 = field.bbox.x1 * pw
                    x2 = field.bbox.x2 * pw
                    # Convert top-left normalized bbox to PDF bottom-left coords
                    y_top = (1.0 - field.bbox.y1) * ph
                    y_bottom = (1.0 - field.bbox.y2) * ph
                    box_w = max(1.0, x2 - x1)
                    box_h = max(1.0, y_top - y_bottom)

                    if field.type == FieldType.CHECKBOX:
                        checked = field.value is True or (
                            isinstance(field.value, str)
                            and field.value.lower() in {"true", "yes", "1", "on", "checked"}
                        )
                        if checked:
                            c.setStrokeColorRGB(0.07, 0.09, 0.15)
                            c.setLineWidth(max(1.2, min(box_w, box_h) * 0.14))
                            c.setLineCap(1)
                            c.setLineJoin(1)
                            p = c.beginPath()
                            p.moveTo(x1 + box_w * 0.2, y_bottom + box_h * 0.48)
                            p.lineTo(x1 + box_w * 0.42, y_bottom + box_h * 0.22)
                            p.lineTo(x1 + box_w * 0.8, y_bottom + box_h * 0.78)
                            c.drawPath(p, stroke=1, fill=0)
                    elif field.type == FieldType.SIGNATURE and isinstance(field.value, str):
                        sig_bytes = _decode_signature_bytes(field.value)
                        if sig_bytes is not None:
                            img_reader = ImageReader(BytesIO(sig_bytes))
                            c.drawImage(
                                img_reader,
                                x1,
                                y_bottom,
                                width=box_w,
                                height=box_h,
                                mask="auto",
                                preserveAspectRatio=True,
                                anchor="c",
                            )
                    else:
                        text = str(field.value)
                        font_size = max(8.0, min(14.0, box_h * 0.62))
                        c.setFillColorRGB(0.07, 0.09, 0.15)
                        c.setFont("Helvetica", font_size)
                        baseline_y = y_bottom + (box_h - font_size) * 0.5 + 1.5
                        c.drawString(x1 + 4, baseline_y, text)

                c.save()
                overlay_buf.seek(0)
                overlay_page = PdfReader(overlay_buf).pages[0]
                page.merge_page(overlay_page)

        out = BytesIO()
        writer.write(out)
        return out.getvalue()
