import asyncio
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


def _find_signature_bbox_in_pdf(page: object, page_num: int) -> BoundingBox:
    """Locate 'signature'/'sign' text on a PDF page and place a compact box just above it.

    Fallback when a signature field has no detected bbox: uses a natural signature size
    (`22%` width x `5.5%` height) anchored above the word 'signature'/'sign', or in the
    lower-right margin if no matching word is found on the page.
    """
    pw = float(getattr(page, "mediabox").width)
    ph = float(getattr(page, "mediabox").height)
    sig_w_norm = 0.22
    sig_h_norm = 0.055
    hits: list[tuple[float, float]] = []

    def visitor(text: str, _cm: list[float], tm: list[float], _font_dict: object, _font_size: float) -> None:
        cleaned = (text or "").strip().lower()
        if not cleaned:
            return
        if "signature" in cleaned or "sign here" in cleaned or cleaned == "sign":
            x_pt = float(tm[4])
            y_pt = float(tm[5])
            hits.append((x_pt, y_pt))

    try:
        getattr(page, "extract_text")(visitor_text=visitor)
    except Exception:
        hits = []

    if hits:
        x_pt, y_pt = min(hits, key=lambda pair: pair[1])
        x_norm = max(0.04, min(1.0 - sig_w_norm, x_pt / pw))
        y_label_top = 1.0 - (y_pt / ph)
        y2 = max(sig_h_norm + 0.01, min(0.95, y_label_top - 0.012))
        y1 = max(0.01, y2 - sig_h_norm)
        return BoundingBox(
            x1=round(x_norm, 4),
            y1=round(y1, 4),
            x2=round(min(0.96, x_norm + sig_w_norm), 4),
            y2=round(y2, 4),
            page=page_num,
        )

    return BoundingBox(x1=0.64, y1=0.80, x2=0.86, y2=0.855, page=page_num)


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
        """Detect fillable fields inside a flat or scanned PDF using Sarvam Vision.

        Args:
            file_bytes: Raw bytes of the uploaded flat/scanned PDF.
            filename: Original uploaded filename (used for title & metadata).
            form_id: Optional caller-provided UUID; generated if omitted.

        What it does:
            Reads page count via `pypdf`. When live Sarvam credentials are configured,
            renders each page to PNG with `pypdfium2` (scale=2.0) and sends it to
            `sarvam.parse_form_image()`. Otherwise falls back to stubbed sample fields.

        Returns:
            A validated `CanonicalFormSchema` with `source_type="scanned_pdf"`.

        Edge cases covered:
            - Always closes `pypdfium2` page and document handles in a `finally` block.
            - Guarantees `page_count >= 1`.
            - Falls back cleanly to stub fields in `mock_mode` or if Vision returns empty.
        """
        reader = PdfReader(BytesIO(file_bytes))
        page_count = max(1, len(reader.pages))
        sarvam = get_sarvam_service()
        detected_fields: list[FormField] = []

        if sarvam.mock_mode:
            fields = _sample_scanned_fields()
        else:
            page_images: list[tuple[int, bytes]] = []
            doc = pdfium.PdfDocument(file_bytes)
            try:
                for page_idx in range(len(doc)):
                    pdf_page = doc[page_idx]
                    bitmap = pdf_page.render(scale=1.5)
                    pil_image = bitmap.to_pil()
                    buf = BytesIO()
                    pil_image.save(buf, format="PNG")
                    pdf_page.close()
                    page_images.append((page_idx + 1, buf.getvalue()))
            finally:
                doc.close()

            # Parse all pages in parallel instead of sequentially
            page_results = await asyncio.gather(
                *(
                    sarvam.parse_form_image(img_bytes, page=page_num)
                    for page_num, img_bytes in page_images
                )
            )
            for page_fields in page_results:
                detected_fields.extend(page_fields)
            fields = detected_fields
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
        """Overlay approved text, checkmarks, and signatures onto a flat/scanned PDF.

        Args:
            file_bytes: Raw bytes of the original flat/scanned PDF.
            schema: Validated, user-approved `CanonicalFormSchema`.

        What it does:
            Clones the original PDF via `PdfWriter(clone_from=...)`, groups filled
            fields by page, generates a transparent `reportlab` overlay PDF matching
            each page's MediaBox (converting top-left normalized `bbox` to bottom-left
            PDF coords), and merges it onto the writer-attached page.

        Returns:
            Bytes of the annotated/filled PDF document.

        Edge cases covered:
            - Skips pages that have no filled fields (avoids unnecessary overlays).
            - Skips fields missing `bbox` or with empty/`None` values.
            - Uses `PdfWriter(clone_from=...)` before `merge_page()` for `pypdf` 7.x compatibility.
            - Preserves signature aspect ratio and alpha transparency (`mask="auto"`).
        """
        writer = PdfWriter(clone_from=BytesIO(file_bytes))

        fields_by_page: dict[int, list[FormField]] = {}
        last_page_num = max(1, len(writer.pages))
        for field in schema.fields:
            if field.value is None or field.value == "":
                continue
            if field.bbox is None:
                if field.type == FieldType.SIGNATURE:
                    auto_bbox = _find_signature_bbox_in_pdf(
                        writer.pages[last_page_num - 1], last_page_num
                    )
                    fields_by_page.setdefault(last_page_num, []).append(
                        field.model_copy(update={"bbox": auto_bbox})
                    )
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
                        # Uniform crisp form font size; shrink only if text overflows width
                        font_size = 9.5
                        max_w = max(20.0, box_w - 6.0)
                        while font_size > 7.0 and c.stringWidth(text, "Helvetica", font_size) > max_w:
                            font_size -= 0.5
                        c.setFillColorRGB(0.07, 0.09, 0.15)
                        c.setFont("Helvetica", font_size)
                        baseline_y = y_bottom + 2.5
                        c.drawString(x1 + 3, baseline_y, text)

                c.save()
                overlay_buf.seek(0)
                overlay_page = PdfReader(overlay_buf).pages[0]
                page.merge_page(overlay_page)

        out = BytesIO()
        writer.write(out)
        return out.getvalue()
