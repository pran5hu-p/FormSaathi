import base64
from io import BytesIO
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.adapters.base import FormAdapter
from app.adapters.scanned_pdf import _find_signature_bbox_in_pdf
from app.schemas.form import (
    BoundingBox,
    CanonicalFormSchema,
    FieldSource,
    FieldType,
    FormField,
)
from app.services.store import get_signature_png

_RADIO_FLAG = 1 << 15  # PDF spec bit 16 (1-indexed)
_PUSHBUTTON_FLAG = 1 << 16  # PDF spec bit 17


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _humanize_label(raw_name: str) -> str:
    cleaned = raw_name.replace("_", " ").replace("-", " ").strip()
    cleaned = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.title() if cleaned else raw_name


def _infer_text_type(name: str) -> FieldType:
    lower = name.lower().replace("_", " ").replace("-", " ")
    if any(k in lower for k in ("date", "dob", "leave from", "leave to")):
        return FieldType.DATE
    if any(k in lower for k in ("phone", "mobile", "contact", "number", "amount", "pin")):
        return FieldType.NUMBER
    return FieldType.TEXT


def _is_reusable_field(label: str) -> bool:
    lower = label.lower()
    return any(
        k in lower
        for k in (
            "full name",
            "name",
            "roll",
            "email",
            "phone",
            "mobile",
            "emergency",
            "hostel",
            "room",
            "address",
            "blood",
        )
    )


def _get_inherited_attr(annot: DictionaryObject, key: str) -> Any:
    current: Any = annot
    visited: set[int] = set()
    while isinstance(current, DictionaryObject) and id(current) not in visited:
        visited.add(id(current))
        if key in current:
            return current[key]
        parent = current.get("/Parent")
        current = parent.get_object() if parent is not None else None
    return None


def _get_full_field_name(annot: DictionaryObject) -> str:
    parts: list[str] = []
    current: Any = annot
    visited: set[int] = set()
    while isinstance(current, DictionaryObject) and id(current) not in visited:
        visited.add(id(current))
        t_val = current.get("/T")
        if t_val is not None:
            parts.append(str(t_val))
        parent = current.get("/Parent")
        current = parent.get_object() if parent is not None else None
    return ".".join(reversed(parts))


def _extract_on_states(annot: DictionaryObject) -> list[str]:
    states: list[str] = []
    ap = annot.get("/AP")
    if ap is None:
        return states
    ap_obj = ap.get_object()
    if not isinstance(ap_obj, DictionaryObject):
        return states
    normal = ap_obj.get("/N")
    if normal is None:
        return states
    normal_obj = normal.get_object()
    if isinstance(normal_obj, DictionaryObject):
        for key in normal_obj.keys():
            key_str = str(key).lstrip("/")
            if key_str and key_str.lower() != "off" and key_str not in states:
                states.append(key_str)
    return states


def _rect_to_bbox(rect: ArrayObject, mediabox: Any, page_num: int) -> BoundingBox | None:
    """Convert a PDF `/Rect` (bottom-left points) to a normalized top-left `BoundingBox`.

    Args:
        rect: PDF widget `/Rect` array `[rx1, ry1, rx2, ry2]`.
        mediabox: Page MediaBox object defining width, height, and origin.
        page_num: 1-indexed page number.

    What it does:
        Translates bottom-left PDF coordinates to top-left origin and divides by
        page width/height so frontend overlays align 1:1 with rendered previews.

    Returns:
        Normalized `BoundingBox` in `[0.0, 1.0]`, or None if invalid/degenerate.

    Edge cases covered:
        - Handles inverted rects (`rx1 > rx2` or `ry1 > ry2`) via `min`/`max`.
        - Clamps out-of-bounds coords to `[0.0, 1.0]`.
        - Returns None on zero-area pages/rects or malformed numeric values.
    """
    try:
        rx1, ry1, rx2, ry2 = (float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3]))
        mb_x1 = float(mediabox.left)
        mb_y1 = float(mediabox.bottom)
        mb_x2 = float(mediabox.right)
        mb_y2 = float(mediabox.top)
        width = mb_x2 - mb_x1
        height = mb_y2 - mb_y1
        if width <= 0 or height <= 0:
            return None

        left = min(rx1, rx2)
        right = max(rx1, rx2)
        bottom = min(ry1, ry2)
        top = max(ry1, ry2)

        x1 = _clamp01((left - mb_x1) / width)
        x2 = _clamp01((right - mb_x1) / width)
        y1 = _clamp01((mb_y2 - top) / height)
        y2 = _clamp01((mb_y2 - bottom) / height)

        if x2 <= x1 or y2 <= y1:
            return None
        return BoundingBox(x1=round(x1, 4), y1=round(y1, 4), x2=round(x2, 4), y2=round(y2, 4), page=page_num)
    except Exception:
        return None


def _has_acroform_fields(file_bytes: bytes) -> bool:
    try:
        reader = PdfReader(BytesIO(file_bytes))
        fields = reader.get_fields()
        return bool(fields)
    except Exception:
        return False


class AcroFormAdapter(FormAdapter):
    """Adapter for interactive fillable PDF forms (AcroForms) using pypdf."""

    @staticmethod
    def can_handle(file_bytes: bytes) -> bool:
        """Check whether a PDF contains interactive AcroForm fields.

        Args:
            file_bytes: Raw bytes of the uploaded PDF document.

        What it does:
            Delegates to `_has_acroform_fields` using `pypdf.PdfReader.get_fields()`.

        Returns:
            True if the PDF has at least one interactive form field, else False.

        Edge cases covered:
            - Corrupted/non-PDF bytes return False instead of raising.
            - Flat/scanned PDFs with no interactive fields return False so they route
              to `ScannedPDFAdapter`.
        """
        return _has_acroform_fields(file_bytes)

    async def extract(
        self,
        file_bytes: bytes,
        filename: str,
        form_id: str | None = None,
    ) -> CanonicalFormSchema:
        """Extract interactive AcroForm widgets into a CanonicalFormSchema.

        Args:
            file_bytes: Raw bytes of an interactive fillable PDF.
            filename: Original uploaded filename (used for title & metadata).
            form_id: Optional caller-provided UUID; generated if omitted.

        What it does:
            Walks every page's `/Annots` for `/Widget` entries, resolves inherited
            attributes (`/FT`, `/Ff`, `/V`) from `/Parent` dictionaries, groups radio
            buttons with the same name into a single `RADIO` field with `options`,
            normalizes `/Rect` widgets to top-left `0..1` `BoundingBox` coords, and
            flags reusable personal fields (`is_reusable=True`).

        Returns:
            A validated `CanonicalFormSchema` with `source_type="acroform"`.

        Edge cases covered:
            - Skips pushbutton widgets (`/Ff` bit 17) and unnamed annotations.
            - Deduplicates grouped radio button widgets across options.
            - Guards against circular `/Parent` references.
            - Clamps slightly out-of-bounds `/Rect` coords to `[0.0, 1.0]`.
            - Infers `date` (`leave_from`, `leave_to`, `dob`) and `number` field types.
        """
        reader = PdfReader(BytesIO(file_bytes))
        resolved_id = form_id or str(uuid4())
        fields: list[FormField] = []
        seen_radios: dict[str, FormField] = {}
        field_index = 0

        for page_idx, page in enumerate(reader.pages, start=1):
            annots = page.get("/Annots")
            if not annots:
                continue
            annots_obj = annots.get_object()
            if not isinstance(annots_obj, list):
                continue

            for annot_ref in annots_obj:
                annot = annot_ref.get_object()
                if not isinstance(annot, DictionaryObject):
                    continue
                if str(annot.get("/Subtype", "")) != "/Widget":
                    continue

                raw_name = _get_full_field_name(annot)
                if not raw_name:
                    continue

                ft = str(_get_inherited_attr(annot, "/FT") or "/Tx")
                ff_raw = _get_inherited_attr(annot, "/Ff")
                ff = int(ff_raw) if ff_raw is not None else 0
                raw_val = _get_inherited_attr(annot, "/V")
                rect = annot.get("/Rect")
                bbox = (
                    _rect_to_bbox(rect.get_object(), page.mediabox, page_idx)
                    if rect is not None
                    else None
                )
                on_states = _extract_on_states(annot)

                if ft == "/Btn" and (ff & _PUSHBUTTON_FLAG):
                    continue

                if ft == "/Btn" and (ff & _RADIO_FLAG):
                    if raw_name in seen_radios:
                        existing = seen_radios[raw_name]
                        for opt in on_states:
                            if opt not in existing.options:
                                existing.options.append(opt)
                        continue
                    field_type = FieldType.RADIO
                    val_str = str(raw_val).lstrip("/") if raw_val is not None else None
                    if val_str and val_str.lower() == "off":
                        val_str = None
                    value: str | bool | None = val_str
                    options = list(on_states)
                elif ft == "/Btn":
                    field_type = FieldType.CHECKBOX
                    val_str = str(raw_val).lstrip("/") if raw_val is not None else ""
                    is_checked = bool(val_str and val_str.lower() != "off")
                    value = True if is_checked else None
                    options = list(on_states)
                elif ft == "/Sig":
                    field_type = FieldType.SIGNATURE
                    value = None
                    options = []
                else:
                    field_type = _infer_text_type(raw_name)
                    val_str = str(raw_val).strip() if raw_val is not None else ""
                    value = val_str if val_str else None
                    options = []

                label = _humanize_label(raw_name.split(".")[-1])
                has_value = value is not None and value != ""
                field_index += 1
                form_field = FormField(
                    id=f"field_{field_index}",
                    label=label,
                    type=field_type,
                    options=options,
                    required=bool(ff & 2),  # PDF spec Required flag (bit 2)
                    target_ref=raw_name,
                    bbox=bbox,
                    value=value,
                    confidence=1.0 if has_value else 0.0,
                    source=FieldSource.MANUAL if has_value else FieldSource.MISSING,
                    is_reusable=_is_reusable_field(label),
                )
                fields.append(form_field)
                if field_type == FieldType.RADIO:
                    seen_radios[raw_name] = form_field

        title = _humanize_label(Path(filename).stem) or "Uploaded Form"
        return CanonicalFormSchema(
            form_id=resolved_id,
            title=title,
            source_type="acroform",
            original_filename=filename,
            page_count=max(1, len(reader.pages)),
            fields=fields,
        )

    async def fill(
        self,
        file_bytes: bytes,
        schema: CanonicalFormSchema,
    ) -> bytes:
        """Populate an AcroForm PDF with HITL-approved values from CanonicalFormSchema.

        Args:
            file_bytes: Raw bytes of the original uploaded PDF.
            schema: Validated, user-approved `CanonicalFormSchema`.

        What it does:
            Clones the original PDF with `PdfWriter(clone_from=...)`, enables
            `/NeedAppearances`, sets `/AS` and `/V` appearance states for checkboxes
            and radio groups (writing `/V` on `/Parent` for radios), and updates text,
            date, and number fields via `update_page_form_field_values()`.

        Returns:
            Bytes of the filled PDF document.

        Edge cases covered:
            - Uses each checkbox/radio widget's real `/AP /N` on-state (not hardcoded `/Yes`).
            - Accepts truthy strings (`"yes"`, `"true"`, `"1"`, `"on"`, `"checked"`) for checkboxes.
            - Skips signature widgets cleanly so PDF structure stays valid.
            - Uses `auto_regenerate=False` for compatibility with `pypdf` 7.x.
        """
        writer = PdfWriter(clone_from=BytesIO(file_bytes))
        writer.set_need_appearances_writer(True)

        field_map = {f.target_ref: f for f in schema.fields}
        page_updates: dict[int, dict[str, str]] = {}

        for page_idx, page in enumerate(writer.pages):
            updates: dict[str, str] = {}
            annots = page.get("/Annots")
            if annots:
                annots_obj = annots.get_object()
                if isinstance(annots_obj, list):
                    for annot_ref in annots_obj:
                        annot = annot_ref.get_object()
                        if not isinstance(annot, DictionaryObject):
                            continue
                        if str(annot.get("/Subtype", "")) != "/Widget":
                            continue
                        raw_name = _get_full_field_name(annot)
                        form_field = field_map.get(raw_name)
                        if form_field is None:
                            continue

                        if form_field.type == FieldType.CHECKBOX:
                            on_states = _extract_on_states(annot)
                            on_value = f"/{on_states[0]}" if on_states else "/Yes"
                            checked = form_field.value is True or (
                                isinstance(form_field.value, str)
                                and form_field.value.lower() in {"true", "yes", "1", "on", "checked"}
                            )
                            chosen = NameObject(on_value if checked else "/Off")
                            annot[NameObject("/AS")] = chosen
                            annot[NameObject("/V")] = chosen
                            updates[raw_name] = str(chosen)
                        elif form_field.type == FieldType.RADIO:
                            selected = (
                                str(form_field.value).lstrip("/")
                                if form_field.value
                                else ""
                            )
                            on_states = _extract_on_states(annot)
                            if selected and selected in on_states:
                                annot[NameObject("/AS")] = NameObject(f"/{selected}")
                            else:
                                annot[NameObject("/AS")] = NameObject("/Off")
                            if selected:
                                parent_ref = annot.get("/Parent")
                                if parent_ref is not None:
                                    parent = parent_ref.get_object()
                                    if isinstance(parent, DictionaryObject):
                                        parent[NameObject("/V")] = NameObject(f"/{selected}")
                                else:
                                    annot[NameObject("/V")] = NameObject(f"/{selected}")
                                updates[raw_name] = f"/{selected}"
                        elif form_field.type == FieldType.SIGNATURE:
                            continue
                        else:
                            updates[raw_name] = (
                                "" if form_field.value is None else str(form_field.value)
                            )

            if updates:
                page_updates[page_idx] = updates

        for page_idx, updates in page_updates.items():
            text_updates = {
                k: v
                for k, v in updates.items()
                if field_map[k].type not in {FieldType.CHECKBOX, FieldType.RADIO, FieldType.SIGNATURE}
            }
            if text_updates:
                writer.update_page_form_field_values(
                    writer.pages[page_idx],
                    text_updates,
                    auto_regenerate=False,
                )

        # Stamp saved signature above "Student Signature" / "Sign" text if available
        sig_bytes: bytes | None = None
        sig_bbox: BoundingBox | None = None
        for f in schema.fields:
            if f.type == FieldType.SIGNATURE and isinstance(f.value, str) and f.value.startswith("data:image/"):
                try:
                    sig_bytes = base64.b64decode(f.value.split(",", 1)[1])
                    sig_bbox = f.bbox
                    break
                except Exception:
                    sig_bytes = None
        if sig_bytes is None:
            sig_bytes = get_signature_png()

        if sig_bytes and len(writer.pages) > 0:
            sig_page_num = sig_bbox.page if sig_bbox else len(writer.pages)
            target_page = writer.pages[min(sig_page_num, len(writer.pages)) - 1]
            resolved_bbox = sig_bbox or _find_signature_bbox_in_pdf(target_page, sig_page_num)
            pw = float(target_page.mediabox.width)
            ph = float(target_page.mediabox.height)
            x1 = resolved_bbox.x1 * pw
            x2 = resolved_bbox.x2 * pw
            y_top = (1.0 - resolved_bbox.y1) * ph
            y_bottom = (1.0 - resolved_bbox.y2) * ph
            overlay_buf = BytesIO()
            c = canvas.Canvas(overlay_buf, pagesize=(pw, ph))
            c.drawImage(
                ImageReader(BytesIO(sig_bytes)),
                x1,
                y_bottom,
                width=max(1.0, x2 - x1),
                height=max(1.0, y_top - y_bottom),
                mask="auto",
                preserveAspectRatio=True,
                anchor="c",
            )
            c.save()
            overlay_buf.seek(0)
            target_page.merge_page(PdfReader(overlay_buf).pages[0])

        out = BytesIO()
        writer.write(out)
        return out.getvalue()
