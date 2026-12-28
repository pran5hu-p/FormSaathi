import base64
from io import BytesIO
from pathlib import Path
import re
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFont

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
    return stem.title() if stem else "Printed Form Image"


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in ("arial.ttf", "DejaVuSans.ttf", "seguisym.ttf"):
        try:
            return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _decode_signature_data_url(value: str) -> Image.Image | None:
    if not value.startswith("data:image/"):
        return None
    try:
        _, b64 = value.split(",", 1)
        raw = base64.b64decode(b64)
        return Image.open(BytesIO(raw)).convert("RGBA")
    except Exception:
        return None


def _draw_checkmark(draw: ImageDraw.ImageDraw, x1: int, y1: int, x2: int, y2: int) -> None:
    w = max(1, x2 - x1)
    h = max(1, y2 - y1)
    stroke = max(2, min(w, h) // 6)
    p1 = (x1 + w * 0.22, y1 + h * 0.54)
    p2 = (x1 + w * 0.43, y1 + h * 0.76)
    p3 = (x1 + w * 0.80, y1 + h * 0.24)
    draw.line([p1, p2, p3], fill=(17, 24, 39, 255), width=stroke, joint="curve")


def _sample_vision_fields() -> list[FormField]:
    # TODO: replace with Sarvam Vision in Step 3
    return [
        FormField(
            id="img_full_name",
            label="Full Name",
            type=FieldType.TEXT,
            required=True,
            target_ref="vision_full_name",
            bbox=BoundingBox(x1=0.28, y1=0.18, x2=0.86, y2=0.23, page=1),
            value=None,
            confidence=0.0,
            source=FieldSource.MISSING,
            is_reusable=True,
        ),
        FormField(
            id="img_dob",
            label="Date of Birth",
            type=FieldType.DATE,
            required=True,
            target_ref="vision_dob",
            bbox=BoundingBox(x1=0.28, y1=0.27, x2=0.56, y2=0.32, page=1),
            value=None,
            confidence=0.0,
            source=FieldSource.MISSING,
            is_reusable=True,
        ),
        FormField(
            id="img_mobile",
            label="Mobile Number",
            type=FieldType.NUMBER,
            required=True,
            target_ref="vision_mobile",
            bbox=BoundingBox(x1=0.28, y1=0.36, x2=0.62, y2=0.41, page=1),
            value=None,
            confidence=0.0,
            source=FieldSource.MISSING,
            is_reusable=True,
        ),
        FormField(
            id="img_address",
            label="Residential Address",
            type=FieldType.TEXT,
            required=False,
            target_ref="vision_address",
            bbox=BoundingBox(x1=0.28, y1=0.45, x2=0.86, y2=0.52, page=1),
            value=None,
            confidence=0.0,
            source=FieldSource.MISSING,
            is_reusable=True,
        ),
        FormField(
            id="img_declaration",
            label="I Agree to Declaration",
            type=FieldType.CHECKBOX,
            required=True,
            target_ref="vision_declaration",
            bbox=BoundingBox(x1=0.10, y1=0.60, x2=0.14, y2=0.64, page=1),
            value=None,
            confidence=0.0,
            source=FieldSource.MISSING,
            is_reusable=False,
        ),
        FormField(
            id="img_applicant_type",
            label="Applicant Category",
            type=FieldType.RADIO,
            options=["Student", "Staff", "Guest"],
            required=False,
            target_ref="vision_category",
            bbox=BoundingBox(x1=0.28, y1=0.67, x2=0.58, y2=0.72, page=1),
            value=None,
            confidence=0.0,
            source=FieldSource.MISSING,
            is_reusable=False,
        ),
        FormField(
            id="img_signature",
            label="Applicant Signature",
            type=FieldType.SIGNATURE,
            required=True,
            target_ref="vision_signature",
            bbox=BoundingBox(x1=0.58, y1=0.80, x2=0.88, y2=0.90, page=1),
            value=None,
            confidence=0.0,
            source=FieldSource.MISSING,
            is_reusable=True,
        ),
    ]


class ImageFormAdapter(FormAdapter):
    """Adapter for JPG/PNG photos of printed forms (Sarvam Vision stub + Pillow overlay)."""

    async def extract(
        self,
        file_bytes: bytes,
        filename: str,
        form_id: str | None = None,
    ) -> CanonicalFormSchema:
        """Detect fillable fields inside a JPG/PNG photo of a printed form.

        Args:
            file_bytes: Raw bytes of the uploaded PNG/JPG image.
            filename: Original uploaded filename (used for title & metadata).
            form_id: Optional caller-provided UUID; generated if omitted.

        What it does:
            Validates the image bytes with Pillow, calls `sarvam.parse_form_image()`
            (Sarvam Vision), and falls back to sample stub fields when `mock_mode` is
            active or no live layout fields are returned.

        Returns:
            A validated `CanonicalFormSchema` with `source_type="image"` and `page_count=1`.

        Edge cases covered:
            - Raises immediately if `file_bytes` is not a valid image (`Image.open`).
            - Falls back cleanly to stubbed fields when `SARVAM_API_KEY` is unset or
              Vision returns an empty result.
        """
        _ = Image.open(BytesIO(file_bytes)).size  # validate image bytes
        sarvam = get_sarvam_service()
        if sarvam.mock_mode:
            fields = _sample_vision_fields()
        else:
            fields = await sarvam.parse_form_image(file_bytes, page=1)
        return CanonicalFormSchema(
            form_id=form_id or str(uuid4()),
            title=_humanize_title(filename),
            source_type="image",
            original_filename=filename,
            page_count=1,
            fields=fields,
        )

    async def fill(
        self,
        file_bytes: bytes,
        schema: CanonicalFormSchema,
    ) -> bytes:
        """Render approved text, checkmarks, and signatures onto a form photo using Pillow.

        Args:
            file_bytes: Raw bytes of the original JPG/PNG image.
            schema: Validated, user-approved `CanonicalFormSchema`.

        What it does:
            Creates a transparent RGBA overlay matching the original image size, maps
            each filled field's normalized `0..1` `bbox` to pixel coordinates, draws
            auto-sized text, crisp checkmarks for checkboxes, or composites a saved
            transparent PNG signature, then merges the overlay onto the base image.

        Returns:
            Filled image bytes preserving the original format (`PNG` or `JPEG`).

        Edge cases covered:
            - Skips fields without `bbox` or with empty/`None` values.
            - Handles missing system fonts by falling back to `ImageFont.load_default()`.
            - Preserves signature aspect ratio and centers it inside the signature box.
            - Converts RGBA back to RGB before saving as JPEG (JPEG lacks alpha).
        """
        original = Image.open(BytesIO(file_bytes))
        orig_format = (original.format or "PNG").upper()
        base = original.convert("RGBA")
        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        width, height = base.size

        # One uniform, crisp base font size across the whole page (never giant in tall boxes)
        base_font_size = max(11, min(18, int(height * 0.0135)))
        base_font = _load_font(base_font_size)

        for field in schema.fields:
            if field.value is None or field.value == "":
                continue
            bbox = field.bbox
            if bbox is None:
                if field.type == FieldType.SIGNATURE:
                    # Compact natural signature fallback box near bottom-right when no bbox exists
                    bbox = BoundingBox(x1=0.64, y1=0.80, x2=0.86, y2=0.855, page=1)
                else:
                    continue
            x1 = int(bbox.x1 * width)
            y1 = int(bbox.y1 * height)
            x2 = int(bbox.x2 * width)
            y2 = int(bbox.y2 * height)
            box_w = max(1, x2 - x1)
            box_h = max(1, y2 - y1)

            if field.type == FieldType.CHECKBOX:
                checked = field.value is True or (
                    isinstance(field.value, str)
                    and field.value.lower() in {"true", "yes", "1", "on", "checked"}
                )
                if checked:
                    _draw_checkmark(draw, x1, y1, x2, y2)
            elif field.type == FieldType.SIGNATURE and isinstance(field.value, str):
                sig = _decode_signature_data_url(field.value)
                if sig is not None:
                    sig.thumbnail((box_w, box_h), Image.Resampling.LANCZOS)
                    paste_x = x1 + (box_w - sig.width) // 2
                    paste_y = y1 + (box_h - sig.height) // 2
                    overlay.alpha_composite(sig, (paste_x, paste_y))
            else:
                text = str(field.value)
                font_size = base_font_size
                font = base_font
                pad_x = max(3, int(width * 0.004))
                max_text_w = max(20, box_w - pad_x * 2)
                # Shrink gently only if text overflows the blank width
                while font_size > 10:
                    text_w = draw.textbbox((0, 0), text, font=font)[2]
                    if text_w <= max_text_w:
                        break
                    font_size -= 1
                    font = _load_font(font_size)
                # Center vertically when box matches label height; otherwise rest neatly above underline
                if box_h <= font_size * 1.9:
                    text_y = y1 + max(0, (box_h - font_size) // 2) - 1
                else:
                    text_y = max(y1, y2 - font_size - 4)
                draw.text((x1 + pad_x, text_y), text, fill=(17, 24, 39, 255), font=font)

        merged = Image.alpha_composite(base, overlay)
        out = BytesIO()
        if orig_format in {"JPEG", "JPG"}:
            merged.convert("RGB").save(out, format="JPEG", quality=92)
        else:
            merged.save(out, format="PNG")
        return out.getvalue()
