"""Isolated Sarvam AI client (Vision, Saaras v4 STT, Sarvam 105B LLM, Bulbul TTS).

Endpoints verified against official Sarvam AI documentation:
- STT (Saaras v4):        POST https://api.sarvam.ai/speech-to-text
- LLM (Sarvam 105B):      POST https://api.sarvam.ai/v2/chat/completions
- TTS (Bulbul v4 Flash):  POST https://api.sarvam.ai/text-to-speech
- Vision (Document AI):   POST https://api.sarvam.ai/doc-ai/v1/job/parse

When SARVAM_API_KEY is unset, all methods cleanly fall back to deterministic mock mode
so the full FormSathi UX can be tested locally without external API calls.
"""

from __future__ import annotations

import asyncio
import base64
from datetime import date
from io import BytesIO
import json
import logging
import os
import re
from typing import Any, Literal

import httpx
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.schemas.form import (
    BoundingBox,
    CanonicalFormSchema,
    FieldSource,
    FieldType,
    FormField,
)
from app.services.store import get_cached_tts_audio, save_cached_tts_audio

logger = logging.getLogger(__name__)

SARVAM_BASE_URL = "https://api.sarvam.ai"
DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
DEFAULT_LIMITS = httpx.Limits(
    max_keepalive_connections=10,
    max_connections=20,
    keepalive_expiry=60.0,
)
MAX_TOKEN_CAP = 48000
MAX_LLM_ATTEMPTS = 4  # initial + up to 3 smart retries

_shared_http_client: httpx.AsyncClient | None = None


async def init_sarvam_client() -> httpx.AsyncClient:
    """Create the shared keep-alive httpx.AsyncClient (called in FastAPI lifespan)."""
    global _shared_http_client
    if _shared_http_client is None or _shared_http_client.is_closed:
        _shared_http_client = httpx.AsyncClient(
            timeout=DEFAULT_TIMEOUT,
            limits=DEFAULT_LIMITS,
        )
    return _shared_http_client


async def close_sarvam_client() -> None:
    """Close the shared httpx.AsyncClient cleanly (called in FastAPI shutdown)."""
    global _shared_http_client
    client = _shared_http_client
    _shared_http_client = None
    if client is not None and not client.is_closed:
        await client.aclose()


def _get_http_client() -> httpx.AsyncClient:
    """Return the shared keep-alive client (lazily initializes for standalone scripts/tests)."""
    global _shared_http_client
    if _shared_http_client is None or _shared_http_client.is_closed:
        _shared_http_client = httpx.AsyncClient(
            timeout=DEFAULT_TIMEOUT,
            limits=DEFAULT_LIMITS,
        )
    return _shared_http_client


class TruncatedLLMResponseError(RuntimeError):
    """Raised when Sarvam stops with finish_reason='length' or returns empty content."""


class ExtractedFieldUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_id: str
    value: str | bool
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    source_snippet: str | None = None

    @field_validator("value", mode="before")
    @classmethod
    def _coerce_numeric_value(cls, v: Any) -> Any:
        # Preserve booleans for checkboxes; coerce int/float (e.g. 21) to str ("21")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return str(v)
        return v


class _VaultSaveItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(..., min_length=1)
    label: str = ""
    value: str = Field(..., min_length=1)


class RambleExtractionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    updates: list[ExtractedFieldUpdate] = Field(default_factory=list)
    save_to_vault: list[_VaultSaveItem] = Field(default_factory=list)
    agent_reply: str = "Got it! I have updated the matching fields."
    needs_followup: bool = False
    used_fallback: bool = False


class _DetectedVisionField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(..., min_length=1)
    type: str = "text"
    options: list[str] = Field(default_factory=list)
    required: bool = False
    blank_id: str | None = None
    block_id: str | None = None
    placement: str | None = None  # "right_of_label" | "left_of_label" | "above_label" | "blank_line"
    bbox: list[float] | None = None


class _DetectedVisionFieldList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: list[_DetectedVisionField] = Field(default_factory=list)


def _detect_blank_lines(image_bytes: bytes) -> list[dict[str, Any]]:
    """Detect real horizontal underline blanks (`______`) in a form image using Pillow.

    Returns a sorted list of normalized blank-line dicts:
        `[{"blank_id": "line_1", "bbox_norm": [x1, y1, x2, y2]}]`
    where `y2` sits just above the underline so drawn text rests cleanly on the line.
    """
    img = Image.open(BytesIO(image_bytes)).convert("L")
    width, height = img.size
    if width < 100 or height < 100:
        return []

    pixels = img.load()
    min_run = max(35, int(width * 0.065))
    margin_x = max(8, int(width * 0.02))
    raw_segments: list[tuple[int, int, int]] = []  # (y, x1, x2)

    for y in range(int(height * 0.05), int(height * 0.96)):
        run_start: int | None = None
        for x in range(margin_x, width - margin_x):
            is_dark = pixels[x, y] < 165
            if is_dark:
                if run_start is None:
                    run_start = x
            elif run_start is not None:
                run_len = x - run_start
                if run_len >= min_run:
                    raw_segments.append((y, run_start, x - 1))
                run_start = None
        if run_start is not None and (width - margin_x - run_start) >= min_run:
            raw_segments.append((y, run_start, width - margin_x - 1))

    # Reject thick solid bars (keep only thin horizontal underline strokes)
    thin_segments: list[tuple[int, int, int]] = []
    for y, x1, x2 in raw_segments:
        sample_xs = [x1 + int((x2 - x1) * f) for f in (0.15, 0.35, 0.5, 0.65, 0.85)]
        above_y = max(0, y - 5)
        below_y = min(height - 1, y + 5)
        above_dark = sum(1 for sx in sample_xs if pixels[sx, above_y] < 165)
        below_dark = sum(1 for sx in sample_xs if pixels[sx, below_y] < 165)
        if above_dark <= 2 and below_dark <= 2:
            thin_segments.append((y, x1, x2))

    # Merge vertically adjacent rows AND small horizontal gaps (<= 2.5% page width)
    # belonging to the same physical underline stroke
    max_gap = max(18, int(width * 0.025))
    merged: list[tuple[int, int, int]] = []
    for y, x1, x2 in thin_segments:
        found_idx: int | None = None
        for idx, (my, mx1, mx2) in enumerate(merged):
            if abs(y - my) <= 4 and x1 <= mx2 + max_gap and x2 >= mx1 - max_gap:
                found_idx = idx
                break
        if found_idx is not None:
            my, mx1, mx2 = merged[found_idx]
            merged[found_idx] = (max(my, y), min(mx1, x1), max(mx2, x2))
        else:
            merged.append((y, x1, x2))

    # Row-major sort: bucket y into ~1.5% page-height rows so a 1px vertical jitter
    # never flips a RIGHT-column blank ahead of a LEFT-column blank on the same row.
    row_band = max(4, int(height * 0.015))
    merged.sort(key=lambda seg: (seg[0] // row_band, seg[1]))

    # Step A: Pair horizontal strokes that form CLOSED empty white rectangles
    # (e.g. boxed text inputs, multi-line address boxes, signature boxes).
    # Consumes both top and bottom strokes so they are never emitted as fake underlines.
    def _has_vertical_edge(x_px: int, y_top: int, y_bot: int) -> bool:
        span = y_bot - y_top
        if span < 12:
            return False
        hits = 0
        samples = min(14, max(5, span // 6))
        for i in range(samples):
            sy = y_top + int(span * (i + 0.5) / samples)
            if any(
                0 <= x_px + dx < width and pixels[x_px + dx, sy] < 175
                for dx in (-2, -1, 0, 1, 2)
            ):
                hits += 1
        return hits >= max(4, int(samples * 0.8))

    def _is_mostly_white(x1_px: int, y1_px: int, x2_px: int, y2_px: int) -> bool:
        ix1 = min(width - 1, x1_px + 5)
        ix2 = max(ix1 + 1, x2_px - 5)
        iy1 = min(height - 1, y1_px + 4)
        iy2 = max(iy1 + 1, y2_px - 4)
        step_x = max(1, (ix2 - ix1) // 10)
        step_y = max(1, (iy2 - iy1) // 6)
        total = 0
        bright = 0
        for yy in range(iy1, iy2, step_y):
            for xx in range(ix1, ix2, step_x):
                total += 1
                if pixels[xx, yy] >= 235:
                    bright += 1
        return total > 0 and (bright / total) >= 0.85

    consumed: set[int] = set()
    closed_boxes: list[tuple[int, list[float]]] = []  # (sort_y, [nx1, ny1, nx2, ny2])
    min_box_h = max(14, int(height * 0.018))
    max_box_h = int(height * 0.25)
    for i, (y1, x1, x2) in enumerate(merged):
        if i in consumed:
            continue
        for j in range(i + 1, len(merged)):
            if j in consumed:
                continue
            y2, bx1, bx2 = merged[j]
            bh = y2 - y1
            if bh < min_box_h:
                continue
            if bh > max_box_h:
                break
            if abs(bx1 - x1) <= max(6, int(width * 0.01)) and abs(bx2 - x2) <= max(6, int(width * 0.01)):
                if (
                    _has_vertical_edge(x1, y1, y2)
                    and _has_vertical_edge(x2, y1, y2)
                    and _is_mostly_white(x1, y1, x2, y2)
                ):
                    pad_x = 3
                    pad_y = 2
                    nx1 = round(max(0.0, (x1 + pad_x) / width), 4)
                    ny1 = round(max(0.0, (y1 + pad_y) / height), 4)
                    nx2 = round(min(1.0, (x2 - pad_x) / width), 4)
                    ny2 = round(min(1.0, (y2 - pad_y) / height), 4)
                    if nx2 > nx1 and ny2 > ny1:
                        closed_boxes.append((y1, [nx1, ny1, nx2, ny2]))
                        consumed.add(i)
                        consumed.add(j)
                        break

    # Step B: Keep unconsumed strokes as normal isolated horizontal underlines (`______`)
    raw_lines: list[tuple[int, list[float]]] = []
    line_h = 0.025
    for i, (y_line, x1, x2) in enumerate(merged):
        if i in consumed:
            continue
        nx1 = round(max(0.0, min(1.0, x1 / width)), 4)
        nx2 = round(max(0.0, min(1.0, x2 / width)), 4)
        ny2 = round(max(0.01, min(0.99, (y_line - 2) / height)), 4)
        ny1 = round(max(0.0, ny2 - line_h), 4)
        if nx2 > nx1 and ny2 > ny1:
            raw_lines.append((y_line, [nx1, ny1, nx2, ny2]))

    # Deterministically drop wrapped continuation lines (only for underlines, never closed boxes)
    filtered_lines: list[tuple[int, list[float]]] = []
    for y_line, box in raw_lines:
        cur_starts_left = box[0] <= 0.18
        cur_is_short_wrap = (box[2] - box[0]) < 0.55
        is_wrap = cur_starts_left and cur_is_short_wrap and any(
            prev[2] >= 0.78 and 0.02 <= (box[3] - prev[3]) <= 0.075
            for _py, prev in filtered_lines
        )
        if is_wrap:
            continue
        filtered_lines.append((y_line, box))

    # Filter out decorative full-width section divider lines directly beneath a filled banner
    combined: list[tuple[int, list[float]]] = list(closed_boxes)
    for y_line, box in filtered_lines:
        y_top_px = max(0, int(box[1] * height))
        x1_px = int(box[0] * width)
        x2_px = int(box[2] * width)
        w_norm = box[2] - box[0]
        if w_norm >= 0.78 and y_top_px > 12:
            sample_xs = [x1_px + int((x2_px - x1_px) * f) for f in (0.1, 0.3, 0.5, 0.7, 0.9)]
            above_vals = [pixels[sx, max(0, y_top_px - 12)] for sx in sample_xs]
            if sum(1 for v in above_vals if 180 <= v <= 240) >= 4:
                continue
        combined.append((y_line, box))

    combined.sort(key=lambda item: (item[0] // row_band, item[1][0]))
    return [
        {"blank_id": f"line_{idx}", "bbox_norm": box}
        for idx, (_sy, box) in enumerate(combined, start=1)
    ]


class _JargonDictionary:
    """Offline Hinglish explanations for mock mode."""

    TERMS: list[tuple[tuple[str, ...], str]] = [
        (
            ("domicile",),
            "Domicile ka matlab hai aap kis state ke permanent resident hain. "
            "Ye Tehsildar/SDM office se bane Domicile Certificate par milta hai.",
        ),
        (
            ("micr",),
            "MICR ek 9-digit bank branch code hota hai. Ye aapki cheque book ke neeche "
            "(cheque number ke bagal me) ya bank passbook ke front page par likha hota hai.",
        ),
        (
            ("ifsc",),
            "IFSC ek 11-character alphanumeric bank branch code hai (jaise SBIN0001234). "
            "Passbook ke first page, cheque leaf, ya net banking app me mil jaata hai.",
        ),
        (
            ("noc",),
            "NOC (No Objection Certificate) ek written permission letter hota hai jo "
            "employer, landlord, ya college department deta hai ki unhe koi objection nahi hai.",
        ),
        (
            ("emergency",),
            "Emergency Contact me kisi trusted family member ya guardian ka 10-digit active "
            "mobile number daalna hota hai jise zaroorat padne par call kiya ja sake.",
        ),
        (
            ("roll",),
            "Roll Number aapke college/university ID card, exam admit card, ya student "
            "portal profile par likha hota hai.",
        ),
        (
            ("leave from", "leave to"),
            "Yahan apni leave ki start/end date likhni hai (format: DD/MM/YYYY), "
            "jisse hostel office departure aur return track kar sake.",
        ),
        (
            ("blood",),
            "Apna Blood Group (jaise O+, A+, B+, AB-) medical card, driving licence, "
            "ya college health record se check karke bhar sakte hain.",
        ),
        (
            ("signature",),
            "Signature pad tab me ek baar apna sign draw karke save kar dein — FormSathi "
            "use automatically signature line par neatly stamp kar dega.",
        ),
    ]

    @classmethod
    def lookup(cls, field_label: str, field_type: str) -> str:
        lower = field_label.lower()
        for keywords, explanation in cls.TERMS:
            if any(k in lower for k in keywords):
                return explanation
        return (
            f"'{field_label}' ({field_type}) field me is form ke hisaab se apni sahi "
            f"aur official detail bharein. Agar ye Aadhaar, college ID, ya passbook par "
            f"likhi hai, to wahan se exact spelling copy karein."
        )


def _choose_llm_budget(
    transcript: str,
    schema: CanonicalFormSchema,
) -> tuple[Literal["low", "medium"], int]:
    """Select `reasoning_effort` and starting `max_tokens` based on complexity.

    Args:
        transcript: User's raw voice/text transcript.
        schema: Current `CanonicalFormSchema` being filled.

    What it does:
        Checks field count, word count, relative-date terms (e.g., `kal`, `tomorrow`),
        and self-correction markers (e.g., `nahi`, `actually`) to pick the smallest
        effective LLM budget.

    Returns:
        Tuple `(reasoning_effort, max_tokens)`:
        - Simple (<=10 fields, <=35 words, clean): `("low", 4000)`
        - Medium (11-24 fields, >35 words, relative dates, or conflicts): `("medium", 6000)`
        - Large (25+ fields): `("medium", 10000)`

    Edge cases covered:
        - Case-insensitive word-boundary regexes prevent false triggers inside words.
    """
    field_count = len(schema.fields)
    word_count = len(transcript.split())
    lower = transcript.lower()

    relative_date_markers = (
        r"\b(kal|parso|aaj|tomorrow|yesterday|today|next\s+\w+|this\s+\w+|agla|agle)\b"
    )
    conflict_markers = (
        r"\b(nahi|actually|instead|sorry|change|correction|galat|wait|no\s+not)\b"
    )

    has_relative_date = bool(re.search(relative_date_markers, lower))
    has_conflict = bool(re.search(conflict_markers, lower))

    if field_count >= 25:
        return "medium", 20000
    if field_count >= 11 or word_count > 35 or has_relative_date or has_conflict:
        return "medium", 12000
    return "low", 8000


SUPPORTED_LANGUAGES: dict[str, tuple[str, str]] = {
    # code: (Human-readable prompt instruction, Bulbul TTS BCP-47 code)
    "hinglish": ("plain Hinglish (Hindi written in Roman English letters)", "hi-IN"),
    "en-IN": ("clear, simple Indian English", "en-IN"),
    "hi-IN": ("simple Hindi (Devanagari script)", "hi-IN"),
    "bn-IN": ("simple Bengali (Bangla script)", "bn-IN"),
    "ta-IN": ("simple Tamil", "ta-IN"),
    "te-IN": ("simple Telugu", "te-IN"),
    "mr-IN": ("simple Marathi", "mr-IN"),
    "gu-IN": ("simple Gujarati", "gu-IN"),
    "kn-IN": ("simple Kannada", "kn-IN"),
    "ml-IN": ("simple Malayalam", "ml-IN"),
    "pa-IN": ("simple Punjabi (Gurmukhi script)", "pa-IN"),
    "od-IN": ("simple Odia", "od-IN"),
}


def resolve_language(language_code: str | None) -> tuple[str, str]:
    """Return `(prompt_label, tts_bcp47_code)` for a saved or detected language."""
    key = (language_code or "hinglish").strip()
    return SUPPORTED_LANGUAGES.get(key, SUPPORTED_LANGUAGES["hinglish"])


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _detect_language_mock(text: str) -> str:
    if re.search(r"[\u0900-\u097F]", text):
        return "hi-IN"
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta-IN"
    if re.search(r"[\u0980-\u09FF]", text):
        return "bn-IN"
    hinglish_markers = ("mera", "meri", "naam", "hai", "se", "tak", "kar", "do", "chahiye", "papa")
    lower = text.lower()
    if any(re.search(rf"\b{m}\b", lower) for m in hinglish_markers):
        return "hi-IN"
    return "en-IN"


def _mock_ramble_extract(
    transcript: str,
    schema: CanonicalFormSchema,
    detected_language: str,
) -> RambleExtractionResult:
    """Deterministic local extractor for Ramble Mode when SARVAM_API_KEY is unset."""
    text = transcript.strip()
    lower = text.lower()
    updates: list[ExtractedFieldUpdate] = []

    def add_if_match(keywords: tuple[str, ...], value: str | bool, conf: float = 0.88) -> None:
        for field in schema.fields:
            fl = f"{field.label} {field.target_ref}".lower()
            if any(k in fl for k in keywords):
                if field.type == FieldType.CHECKBOX and isinstance(value, bool):
                    updates.append(
                        ExtractedFieldUpdate(
                            field_id=field.id,
                            value=value,
                            confidence=conf,
                            source_snippet=text[:120],
                        )
                    )
                    return
                if field.type == FieldType.RADIO and isinstance(value, str):
                    for opt in field.options:
                        if opt.lower() == value.lower():
                            updates.append(
                                ExtractedFieldUpdate(
                                    field_id=field.id,
                                    value=opt,
                                    confidence=conf,
                                    source_snippet=text[:120],
                                )
                            )
                            return
                elif field.type not in {FieldType.CHECKBOX, FieldType.SIGNATURE}:
                    updates.append(
                        ExtractedFieldUpdate(
                            field_id=field.id,
                            value=value,
                            confidence=conf,
                            source_snippet=text[:120],
                        )
                    )
                    return

    # Full name
    m_name = re.search(
        r"(?:my name is|i am|mera naam|naam hai|naam)\s+([A-Za-z][A-Za-z\s]{1,35}?)(?:\s+(?:hai|and|aur|,|\.|roll|room|hostel|leaving|leave|phone|contact|number|emergency)|$)",
        text,
        re.IGNORECASE,
    )
    if m_name:
        add_if_match(("full name", "full_name", "name"), m_name.group(1).strip().title(), 0.92)

    # Roll number
    m_roll = re.search(r"roll(?:\s+number|\s+no\.?)?\s*(?:is|hai|:)?\s*([A-Za-z0-9\-/]{4,15})", text, re.IGNORECASE)
    if m_roll:
        add_if_match(("roll",), m_roll.group(1).upper(), 0.91)

    # Phone / emergency contact (10-digit Indian mobile)
    m_phone = re.search(r"\b([6-9]\d{9})\b", text)
    if m_phone:
        add_if_match(("emergency", "mobile", "phone", "contact"), m_phone.group(1), 0.93)

    # Hostel / Room (skip "room type ...")
    m_room = re.search(
        r"(?:hostel|room(?!\s+type\b))(?:\s+no\.?|\s+number)?\s*(?:is|hai|:)?\s*([A-Za-z0-9\-/ ]{2,18}?)(?:\s*(?:,|and|aur|\.|leave|from|phone|emergency|reason)|$)",
        text,
        re.IGNORECASE,
    )
    if m_room:
        add_if_match(("hostel", "room"), m_room.group(1).strip().upper(), 0.84)

    # Dates (DD/MM/YYYY or DD-MM-YYYY)
    dates = re.findall(r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\b", text)
    if len(dates) >= 1:
        add_if_match(("leave from", "from", "dob", "date of birth"), dates[0].replace("-", "/"), 0.86)
    if len(dates) >= 2:
        add_if_match(("leave to", "to date", "leave_to"), dates[1].replace("-", "/"), 0.86)

    # Reason for leave
    m_reason = re.search(
        r"(?:reason|because|wajah|for)\s+(?:is\s+|hai\s+)?([A-Za-z0-9 ,]{3,60}?)(?:\s*(?:\.|and my|aur|emergency|phone|parents|informed)|$)",
        text,
        re.IGNORECASE,
    )
    if m_reason and "leave" not in m_reason.group(1).lower():
        reason_val = m_reason.group(1).strip().capitalize()
        add_if_match(("reason",), reason_val, 0.78)

    # Room type radio
    for opt in ("single", "double", "triple"):
        if re.search(rf"\b{opt}\b", lower):
            add_if_match(("room type", "room_type"), opt.title(), 0.9)
            break

    # Parents informed checkbox
    if any(k in lower for k in ("parents informed", "informed parents", "papa ko bata", "ghar bata", "agreed", "confirm")):
        add_if_match(("parents", "informed", "declaration", "confirm"), True, 0.89)

    updated_ids = {u.field_id for u in updates}
    missing = [
        f.label
        for f in schema.fields
        if f.id not in updated_ids
        and (f.value is None or f.value == "")
        and f.type != FieldType.SIGNATURE
    ]

    if not updates and re.search(
        r"\b(eat|lunch|dinner|breakfast|weather|joke|movie|song|code|recipe|who is|what is the capital)\b",
        lower,
    ):
        redirect = (
            "Main sirf is form ko bharne me help kar sakta hoon. Kripya missing form fields batayein."
            if detected_language in {"hi-IN", "hinglish"}
            else "I can only help you fill out this form. Please share the missing form details."
        )
        return RambleExtractionResult(updates=[], agent_reply=redirect, needs_followup=True)

    if detected_language in {"hi-IN", "hinglish"}:
        if updates and missing:
            reply = (
                f"Maine {len(updates)} field update kar diye hain. "
                f"Abhi sirf {', '.join(missing[:2])} baki hai — kya aap bata sakte hain?"
            )
        elif updates:
            reply = f"Shabash! Saare {len(updates)} details update ho gaye hain. Ek baar review karke approve kar dein."
        else:
            reply = "Mujhe is note se clear field nahi mila. Jaise naam, roll number, ya leave date bol sakte hain."
    else:
        if updates and missing:
            reply = (
                f"Updated {len(updates)} field(s). "
                f"Still missing: {', '.join(missing[:2])}. Could you share those?"
            )
        elif updates:
            reply = f"All set! Updated {len(updates)} field(s). Please review and approve."
        else:
            reply = "I couldn't match any fields from that note. Try mentioning your name, dates, or contact number."

    return RambleExtractionResult(
        updates=updates,
        agent_reply=reply,
        needs_followup=bool(missing),
    )


class SarvamService:
    """Async client wrapper for Sarvam AI APIs with automatic mock fallback."""

    def __init__(self) -> None:
        self.api_key = os.getenv("SARVAM_API_KEY", "").strip()

    @property
    def mock_mode(self) -> bool:
        return not bool(self.api_key)

    def _headers(self, json_content: bool = True) -> dict[str, str]:
        headers = {"api-subscription-key": self.api_key}
        if json_content:
            headers["Content-Type"] = "application/json"
        return headers

    def _encode_image_data_uri(
        self,
        image_bytes: bytes,
        max_side: int = 1280,
        draw_ruler: bool = False,
    ) -> str:
        """Normalize form image to a crisp base64 data URI for Sarvam Token Factory `gemma4`.

        When `draw_ruler=True`, adds ultra-faint `0..1000` coordinate gridlines and edge labels
        on the copy sent to `gemma4` ONLY (never modifies the displayed/saved form image).
        This anchors vertical/horizontal positions and dramatically reduces downward drift.
        """
        img = Image.open(BytesIO(image_bytes)).convert("RGB")
        if max(img.size) > max_side:
            img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)

        if draw_ruler:
            from PIL import ImageDraw, ImageFont

            base = img.convert("RGBA")
            overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(overlay)
            w, h = base.size
            try:
                font = ImageFont.truetype("arial.ttf", max(12, min(18, w // 60)))
            except OSError:
                font = ImageFont.load_default()

            line_rgba = (220, 38, 38, 55)     # subtle translucent red hairlines
            tick_rgba = (220, 38, 38, 170)    # crisp edge tick marks
            label_bg = (255, 255, 255, 200)
            label_fg = (185, 28, 28, 235)

            # Major ticks/lines every 100 units (100..900)
            for v in range(100, 1000, 100):
                xp = int(w * v / 1000)
                yp = int(h * v / 1000)
                d.line([(xp, 0), (xp, h)], fill=line_rgba, width=1)
                d.line([(0, yp), (w, yp)], fill=line_rgba, width=1)
                # Edge tick labels (top + bottom for X, left + right for Y)
                txt = str(v)
                d.rectangle([xp - 14, 2, xp + 14, 18], fill=label_bg)
                d.text((xp - 12, 2), txt, fill=label_fg, font=font)
                d.rectangle([xp - 14, h - 18, xp + 14, h - 2], fill=label_bg)
                d.text((xp - 12, h - 18), txt, fill=label_fg, font=font)

                d.rectangle([2, yp - 9, 30, yp + 9], fill=label_bg)
                d.text((3, yp - 8), txt, fill=label_fg, font=font)
                d.rectangle([w - 30, yp - 9, w - 2, yp + 9], fill=label_bg)
                d.text((w - 29, yp - 8), txt, fill=label_fg, font=font)

            # Minor ticks every 50 units along the outer borders
            for v in range(50, 1000, 100):
                xp = int(w * v / 1000)
                yp = int(h * v / 1000)
                d.line([(xp, 0), (xp, 8)], fill=tick_rgba, width=2)
                d.line([(xp, h - 8), (xp, h)], fill=tick_rgba, width=2)
                d.line([(0, yp), (8, yp)], fill=tick_rgba, width=2)
                d.line([(w - 8, yp), (w, yp)], fill=tick_rgba, width=2)

            img = Image.alpha_composite(base, overlay).convert("RGB")

        buf = BytesIO()
        img.save(buf, format="PNG", optimize=True)
        raw = buf.getvalue()
        mime = "image/png"
        if len(raw) > 2_500_000:
            buf = BytesIO()
            img.save(buf, format="JPEG", quality=88, optimize=True)
            raw = buf.getvalue()
            mime = "image/jpeg"
        b64 = base64.b64encode(raw).decode("ascii")
        return f"data:{mime};base64,{b64}"

    def _snap_gemma_fields_to_grid(
        self,
        image_bytes: bytes,
        fields: list[FormField],
    ) -> list[FormField]:
        """Snap `gemma4` boxes to real white grid cells & skip shaded blocked cells.

        Uses pure Pillow pixel analysis (no extra dependencies). Leaves boxes untouched
        when no crisp rectangular grid exists (e.g. prose/underline forms).
        """
        img = Image.open(BytesIO(image_bytes)).convert("L")
        w, h = img.size
        if w < 200 or h < 200:
            return fields

        # Work on a downscaled grayscale copy for speed (~750px wide)
        scale = min(1.0, 900.0 / max(w, h))
        sw, sh = max(100, int(w * scale)), max(100, int(h * scale))
        small = img.resize((sw, sh), Image.Resampling.BILINEAR)
        px = small.load()

        # Detect dark horizontal & vertical line pixels (threshold < 165)
        h_thresh = max(30, int(sw * 0.04))
        v_thresh = max(12, int(sh * 0.015))
        h_rows: list[tuple[int, int, int]] = []  # (y, x1, x2)
        for y in range(int(sh * 0.05), int(sh * 0.96)):
            run: int | None = None
            for x in range(sw):
                if px[x, y] < 170:
                    if run is None:
                        run = x
                elif run is not None:
                    if x - run >= h_thresh:
                        h_rows.append((y, run, x - 1))
                    run = None
            if run is not None and sw - run >= h_thresh:
                h_rows.append((y, run, sw - 1))

        # Cluster nearby horizontal lines by y
        h_lines_y: list[int] = []
        for y, _x1, _x2 in h_rows:
            if not h_lines_y or abs(y - h_lines_y[-1]) > 2:
                h_lines_y.append(y)

        # Detect vertical grid segments on x columns that have many dark pixels
        col_counts = [0] * sw
        for x in range(sw):
            c = 0
            for y in range(int(sh * 0.05), int(sh * 0.96)):
                if px[x, y] < 170:
                    c += 1
            col_counts[x] = c

        def _has_h_stroke(y_px: int, x1_px: int, x2_px: int) -> bool:
            if y_px < 0 or y_px >= sh or x2_px <= x1_px:
                return False
            sample_n = min(12, max(4, (x2_px - x1_px) // 6))
            hits = 0
            for i in range(sample_n):
                sx = x1_px + int((x2_px - x1_px) * (i + 0.5) / sample_n)
                if any(px[sx, min(sh - 1, max(0, y_px + dy))] < 175 for dy in (-1, 0, 1)):
                    hits += 1
            return hits >= max(3, int(sample_n * 0.7))

        def _has_v_stroke(x_px: int, y1_px: int, y2_px: int) -> bool:
            if x_px < 0 or x_px >= sw or y2_px <= y1_px:
                return False
            sample_n = min(8, max(3, (y2_px - y1_px) // 4))
            hits = 0
            for i in range(sample_n):
                sy = y1_px + int((y2_px - y1_px) * (i + 0.5) / sample_n)
                if any(px[min(sw - 1, max(0, x_px + dx)), sy] < 175 for dx in (-1, 0, 1)):
                    hits += 1
            return hits >= max(2, int(sample_n * 0.65))

        def _cell_mean_brightness(x1_px: int, y1_px: int, x2_px: int, y2_px: int) -> float:
            ix1 = min(sw - 1, x1_px + 3)
            ix2 = max(ix1 + 1, x2_px - 3)
            iy1 = min(sh - 1, y1_px + 2)
            iy2 = max(iy1 + 1, y2_px - 2)
            step_x = max(1, (ix2 - ix1) // 10)
            step_y = max(1, (iy2 - iy1) // 6)
            vals: list[int] = []
            for yy in range(iy1, iy2, step_y):
                for xx in range(ix1, ix2, step_x):
                    vals.append(int(px[xx, yy]))
            return sum(vals) / len(vals) if vals else 255.0

        def _cell_background_percentile(x1_px: int, y1_px: int, x2_px: int, y2_px: int) -> int:
            # 75th percentile ignores thin printed text/dots and reveals true white (255) vs grey (~205) bg
            ix1 = min(sw - 1, x1_px + 3)
            ix2 = max(ix1 + 1, x2_px - 3)
            iy1 = min(sh - 1, y1_px + 2)
            iy2 = max(iy1 + 1, y2_px - 2)
            step_x = max(1, (ix2 - ix1) // 12)
            step_y = max(1, (iy2 - iy1) // 8)
            vals: list[int] = []
            for yy in range(iy1, iy2, step_y):
                for xx in range(ix1, ix2, step_x):
                    vals.append(int(px[xx, yy]))
            if not vals:
                return 255
            vals.sort()
            return vals[int(len(vals) * 0.75)]

        def _find_enclosing_cell(cx: int, cy: int) -> tuple[int, int, int, int] | None:
            # Find nearest horizontal border above and below cy within reasonable row height
            max_row_h = int(sh * 0.055)
            y_top: int | None = None
            y_bot: int | None = None
            for hy in h_lines_y:
                if cy - max_row_h <= hy < cy and _has_h_stroke(hy, max(0, cx - 18), min(sw - 1, cx + 18)):
                    y_top = hy
                elif cy < hy <= cy + max_row_h and _has_h_stroke(hy, max(0, cx - 18), min(sw - 1, cx + 18)):
                    y_bot = hy
                    break
            if y_top is None or y_bot is None or (y_bot - y_top) < 8:
                return None

            # Expand left and right until vertical border line or end of horizontal stroke
            x_left: int | None = None
            x_right: int | None = None
            for x in range(cx, max(0, cx - int(sw * 0.45)), -1):
                if col_counts[x] >= v_thresh and _has_v_stroke(x, y_top, y_bot):
                    x_left = x
                    break
            for x in range(cx, min(sw - 1, cx + int(sw * 0.45))):
                if col_counts[x] >= v_thresh and _has_v_stroke(x, y_top, y_bot):
                    x_right = x
                    break
            # Some forms (e.g. IRS right-most amount column) have no outer vertical border:
            # fall back to the right/left end of the horizontal border line itself.
            if x_right is None and x_left is not None:
                for x in range(cx, min(sw - 1, cx + int(sw * 0.45))):
                    if px[x, y_top] >= 185 and px[x, y_bot] >= 185:
                        if x - x_left >= 18:
                            x_right = x - 1
                        break
            if x_left is None or x_right is None or (x_right - x_left) < 12:
                return None
            return (x_left, y_top, x_right, y_bot)

        snapped: list[FormField] = []
        seen_cells: set[tuple[int, int, int, int]] = set()
        for f in fields:
            if not f.bbox or f.type in (FieldType.SIGNATURE, FieldType.CHECKBOX):
                snapped.append(f)
                continue

            cx = int(((f.bbox.x1 + f.bbox.x2) / 2.0) * sw)
            cy = int(((f.bbox.y1 + f.bbox.y2) / 2.0) * sh)
            cell = _find_enclosing_cell(cx, cy)

            if cell is not None:
                x1p, y1p, x2p, y2p = cell
                cell_w_norm = (x2p - x1p) / sw

                # If gemma4 landed on a narrow printed line-number box (e.g. [1], [2], [14]),
                # automatically shift right to the empty white amount cell beside it.
                if cell_w_norm < 0.058:
                    right_probe_x = min(sw - 5, x2p + max(18, int(sw * 0.04)))
                    right_cell = _find_enclosing_cell(right_probe_x, (y1p + y2p) // 2)
                    if right_cell is not None:
                        rx1, ry1, rx2, ry2 = right_cell
                        if (rx2 - rx1) > (x2p - x1p) * 1.6:
                            x1p, y1p, x2p, y2p = rx1, ry1, rx2, ry2
                            cell = right_cell

                # Skip grey/shaded blocked ("do not enter") cells
                bg = _cell_background_percentile(x1p, y1p, x2p, y2p)
                if bg < 238:
                    continue

                # Avoid exact duplicate boxes on the same physical cell
                key = (x1p // 4, y1p // 4, x2p // 4, y2p // 4)
                if key in seen_cells:
                    continue
                seen_cells.add(key)

                # Inset slightly inside the cell border for clean visuals & text padding
                pad = 1
                new_bbox = BoundingBox(
                    x1=round(max(0.0, (x1p + pad) / sw), 4),
                    y1=round(max(0.0, (y1p + pad) / sh), 4),
                    x2=round(min(1.0, (x2p - pad) / sw), 4),
                    y2=round(min(1.0, (y2p - pad) / sh), 4),
                    page=f.bbox.page,
                )
                snapped.append(f.model_copy(update={"bbox": new_bbox}))
            else:
                # Non-grid box: still drop if clearly covering a dark/grey shaded block
                x1p = int(f.bbox.x1 * sw)
                y1p = int(f.bbox.y1 * sh)
                x2p = int(f.bbox.x2 * sw)
                y2p = int(f.bbox.y2 * sh)
                if _cell_background_percentile(x1p, y1p, x2p, y2p) < 235 and _cell_mean_brightness(x1p, y1p, x2p, y2p) < 220:
                    continue
                snapped.append(f)

        return snapped

    async def _parse_form_image_with_gemma(
        self,
        image_bytes: bytes,
        page: int = 1,
    ) -> list[FormField]:
        """Detect fillable form fields and exact bounding boxes directly via Sarvam `gemma4`."""
        data_uri = self._encode_image_data_uri(image_bytes, draw_ruler=True)
        prompt = (
            "You are FormSathi's visual form-field detector. Look carefully at this form image "
            "and identify EVERY fillable input field with its EXACT bounding box.\n\n"
            "WHAT TO DETECT:\n"
            "1. Empty white table cells / grid boxes — return ONE separate field per individual cell "
            "(never merge multiple columns in a row into one wide box).\n"
            "2. NUMBERED FORM ROWS (like `1`, `2`, `3`, ..., `23`): when a row has a small box "
            "holding the printed line number, NEVER place the bounding box over that printed number — "
            "place it over the EMPTY WHITE input box immediately to the RIGHT of that line number!\n"
            "3. Blank horizontal underline fields (`______`) — even when embedded mid-sentence. "
            "If a single blank wraps onto the very next line with no new label, keep it as ONE field "
            "using the first line's box.\n"
            "4. Empty date sub-boxes (Day / Month / Year) or short text fields with NO underline beside "
            "a colon label.\n"
            "5. Empty square checkboxes (`□`) — place the box tightly around the square itself, "
            "with `type`: \"checkbox\".\n"
            "6. Signature areas — set `type`: \"signature\" and place the box immediately ABOVE "
            "the signature label/line.\n\n"
            "WHAT TO SKIP (CRITICAL):\n"
            "- NEVER detect grey/shaded/hatched blocked cells ('do not enter' cells).\n"
            "- NEVER detect pre-printed text values or row labels (like '3-year property', '25 yrs.', 'MM', 'S/L', '2023').\n"
            "- NEVER detect section headers, titles, instructions, legal notes, decorative divider "
            "lines under banners, or page footers.\n"
            "- Place each bounding box strictly INSIDE the empty white fillable area itself — "
            "never over the printed label text, and never stacked blindly on the right margin.\n\n"
            "COORDINATE FORMAT (USE THE RED RULER!):\n"
            "- Faint red gridlines and numbers (`100` to `900`) are drawn on the image edges to give you "
            "an exact `0..1000` coordinate system (top-left is `[0, 0]`, bottom-right is `[1000, 1000]`). "
            "READ these red gridlines carefully for EVERY box instead of estimating from scratch — "
            "this prevents vertical/horizontal drift.\n"
            "- Minor red ticks on the borders mark every `50` units (`50, 150, 250, ...`).\n"
            "- Ignore the red gridlines themselves as form fields.\n"
            "- Return `bbox` as `[x1, y1, x2, y2]` using INTEGER coordinates from `0` to `1000`, "
            "where `x1` is left edge, `y1` is top edge, `x2` is right edge, `y2` is bottom edge "
            "(x2 > x1, y2 > y1).\n"
            "- Allowed `type` values: `text`, `date`, `number`, `checkbox`, `radio`, `signature`.\n"
            "- Give each field a clear, concise human-readable `label` (for table cells include "
            "row and column, e.g. \"6(a) Description of property\", \"19a(b) Month and year placed in service\").\n\n"
            "Return ONLY valid JSON matching this exact shape (no markdown fences, no commentary):\n"
            '{"fields": [{"label": "Full Name", "type": "text", "options": [], '
            '"required": false, "bbox": [240, 120, 620, 150]}]}'
        )

        client = _get_http_client()
        max_tokens = 12000
        last_err: Exception | None = None
        detected: _DetectedVisionFieldList | None = None

        for attempt in range(2):
            try:
                resp = await client.post(
                    f"{SARVAM_BASE_URL}/v2/chat/completions",
                    headers=self._headers(json_content=True),
                    json={
                        "model": "gemma4",
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": prompt},
                                    {"type": "image_url", "image_url": {"url": data_uri}},
                                ],
                            }
                        ],
                        "temperature": 0.1,
                        "top_p": 0.95,
                        "max_tokens": max_tokens,
                    },
                    timeout=httpx.Timeout(120.0, connect=10.0),
                )
                if resp.status_code >= 400:
                    raise RuntimeError(
                        f"Sarvam gemma4 failed ({resp.status_code}): {resp.text[:300]}"
                    )
                data = resp.json()
                choice = data["choices"][0]
                if choice.get("finish_reason") == "length":
                    raise TruncatedLLMResponseError(
                        f"gemma4 response truncated at max_tokens={max_tokens}"
                    )
                content = choice.get("message", {}).get("content")
                if not content or not str(content).strip():
                    raise TruncatedLLMResponseError(
                        f"gemma4 returned empty content at max_tokens={max_tokens}"
                    )
                cleaned = _strip_json_fences(str(content))
                detected = _DetectedVisionFieldList.model_validate_json(cleaned)
                break
            except TruncatedLLMResponseError as exc:
                last_err = exc
                max_tokens = min(MAX_TOKEN_CAP, max_tokens * 2)
                logger.warning("gemma4 attempt %d truncated (%s); retrying.", attempt + 1, exc)
            except Exception as exc:
                last_err = exc
                logger.warning("gemma4 attempt %d failed (%s): %s", attempt + 1, type(exc).__name__, exc)
                break

        if detected is None or not detected.fields:
            raise RuntimeError(f"gemma4 returned no valid fields: {last_err or 'empty'}")

        valid_types = {t.value for t in FieldType}
        parsed: list[FormField] = []
        for idx, item in enumerate(detected.fields, start=1):
            raw_type = item.type.strip().lower()
            field_type = FieldType(raw_type) if raw_type in valid_types else FieldType.TEXT
            bbox: BoundingBox | None = None
            if isinstance(item.bbox, (list, tuple)) and len(item.bbox) == 4:
                try:
                    vals = [float(v) for v in item.bbox]
                    scale = 1000.0 if max(vals) > 1.01 else 1.0
                    x1, y1, x2, y2 = (max(0.0, min(1.0, v / scale)) for v in vals)
                    if x2 > x1 and y2 > y1:
                        bbox = BoundingBox(
                            x1=round(x1, 4),
                            y1=round(y1, 4),
                            x2=round(x2, 4),
                            y2=round(y2, 4),
                            page=page,
                        )
                except (TypeError, ValueError):
                    bbox = None

            label_clean = item.label.strip()
            if not label_clean:
                continue
            slug = re.sub(r"[^a-z0-9]+", "_", label_clean.lower()).strip("_") or f"field_{idx}"
            is_reusable = field_type != FieldType.SIGNATURE and any(
                k in label_clean.lower()
                for k in (
                    "name", "dob", "birth", "mobile", "phone", "email", "address",
                    "father", "mother", "roll", "city", "state", "pin", "zip",
                    "country", "blood", "aadhaar", "pan", "nationality",
                )
            )
            parsed.append(
                FormField(
                    id=f"img_{slug[:28]}_{idx}",
                    label=label_clean,
                    type=field_type,
                    options=[opt.strip() for opt in item.options if opt.strip()],
                    required=bool(item.required),
                    target_ref=f"vision_{slug[:28]}_{idx}",
                    bbox=bbox,
                    value=None,
                    confidence=0.0,
                    source=FieldSource.MISSING,
                    is_reusable=is_reusable,
                )
            )

        if not parsed:
            raise RuntimeError("gemma4 produced zero usable FormField items.")
        try:
            parsed = self._snap_gemma_fields_to_grid(image_bytes, parsed)
        except Exception as exc:
            logger.warning("Grid cell snapping failed (%s); keeping raw gemma4 boxes.", exc)
        return parsed

    def _is_grid_table_form(self, image_bytes: bytes) -> bool:
        """Detect whether a form image is a dense boxed/table grid (e.g. IRS Form 4562).

        Returns `True` when the page has multiple long vertical column dividers AND
        multiple long horizontal row dividers — ideal for `gemma4` + grid snapping.
        Returns `False` for underline/prose forms (e.g. JoSAA), which get pixel-exact
        underline alignment from `sarvam-vision-v1` + `_detect_blank_lines()`.
        """
        img = Image.open(BytesIO(image_bytes)).convert("L")
        w, h = img.size
        if w < 200 or h < 200:
            return False

        # Preserve crisp 1px borders: only downscale huge images using NEAREST
        if max(w, h) > 1600:
            scale = 1200.0 / max(w, h)
            sw, sh = max(100, int(w * scale)), max(100, int(h * scale))
            small = img.resize((sw, sh), Image.Resampling.NEAREST)
        else:
            sw, sh = w, h
            small = img
        px = small.load()

        # Count vertical columns that contain at least 8% page height of dark border pixels
        min_v_run = max(25, int(sh * 0.08))
        v_cols: list[int] = []
        for x in range(int(sw * 0.04), int(sw * 0.96)):
            best_run = 0
            cur = 0
            for y in range(int(sh * 0.05), int(sh * 0.95)):
                if px[x, y] < 180:
                    cur += 1
                    if cur > best_run:
                        best_run = cur
                else:
                    cur = 0
            if best_run >= min_v_run:
                if not v_cols or x - v_cols[-1] > max(6, sw // 60):
                    v_cols.append(x)

        # Count distinct long horizontal rows spanning >= 45% page width
        min_h_run = int(sw * 0.45)
        h_rows: list[int] = []
        for y in range(int(sh * 0.05), int(sh * 0.95)):
            best_run = 0
            cur = 0
            for x in range(int(sw * 0.04), int(sw * 0.96)):
                if px[x, y] < 180:
                    cur += 1
                    if cur > best_run:
                        best_run = cur
                else:
                    cur = 0
            if best_run >= min_h_run:
                if not h_rows or y - h_rows[-1] > 4:
                    h_rows.append(y)

        is_grid = len(v_cols) >= 4 and len(h_rows) >= 8
        logger.info(
            "Form layout classifier: v_cols=%d, h_rows=%d -> %s",
            len(v_cols),
            len(h_rows),
            "GRID (gemma4)" if is_grid else "UNDERLINE/PROSE (sarvam-vision-v1)",
        )
        return is_grid

    async def parse_form_image(self, image_bytes: bytes, page: int = 1) -> list[FormField]:
        """Parse a form image using the best pipeline for its layout.

        Args:
            image_bytes: PNG/JPG bytes of a single form page.
            page: 1-indexed page number assigned to returned `BoundingBox` entries.

        What it does:
            - **Dense grid/table forms** (e.g. IRS Form 4562): routes to Sarvam Token Factory
              multimodal `gemma4` (with `0..1000` coordinate ruler + Pillow grid snapping),
              falling back to `sarvam-vision-v1` if `gemma4` fails.
            - **Underline/prose forms** (e.g. JoSAA): routes directly to
              `sarvam-vision-v1` + `_detect_blank_lines()` + `sarvam-105b` for pixel-exact
              underline alignment with zero downward drift.

        Returns:
            List of detected `FormField` items (`[]` only in `mock_mode`).
        """
        if self.mock_mode:
            return []

        if self._is_grid_table_form(image_bytes):
            try:
                fields = await self._parse_form_image_with_gemma(image_bytes, page=page)
                logger.info(
                    "parse_form_image: gemma4 detected %d fields on page %d.",
                    len(fields),
                    page,
                )
                return fields
            except Exception as exc:
                logger.warning(
                    "parse_form_image: gemma4 failed (%s); falling back to sarvam-vision-v1.",
                    exc,
                )

        client = _get_http_client()
        # 1. Submit async Vision parse job
        submit_resp = await client.post(
            f"{SARVAM_BASE_URL}/doc-ai/v1/job/parse",
            headers=self._headers(json_content=False),
            files={"file": (f"page_{page}.png", image_bytes, "image/png")},
            data={
                "model": "sarvam-vision-v1",
                "language": "en-IN",
                "output_format": "json",
            },
        )
        if submit_resp.status_code >= 400:
            raise RuntimeError(
                f"Sarvam Vision submit failed ({submit_resp.status_code}): {submit_resp.text[:240]}"
            )
        job_id = str(submit_resp.json().get("job_id") or "").strip()
        if not job_id:
            raise RuntimeError("Sarvam Vision did not return a job_id.")

        # 2. Poll job status fast (0.5s interval, capped at ~45s)
        terminal = {"completed", "partially_completed", "failed", "rejected"}
        final_status = "pending"
        for _ in range(90):
            st_resp = await client.get(
                f"{SARVAM_BASE_URL}/doc-ai/v1/job/{job_id}/status",
                headers=self._headers(json_content=False),
            )
            if st_resp.status_code >= 400:
                raise RuntimeError(
                    f"Sarvam Vision status failed ({st_resp.status_code}): {st_resp.text[:240]}"
                )
            final_status = str(st_resp.json().get("status") or "pending")
            if final_status in terminal:
                break
            await asyncio.sleep(0.5)

        if final_status not in {"completed", "partially_completed"}:
            raise RuntimeError(f"Sarvam Vision job ended with status '{final_status}'.")

        # 3. Fetch layout blocks + normalized bbox_norm
        res_resp = await client.get(
            f"{SARVAM_BASE_URL}/doc-ai/v1/job/{job_id}/results",
            headers=self._headers(json_content=False),
        )
        if res_resp.status_code >= 400:
            raise RuntimeError(
                f"Sarvam Vision results failed ({res_resp.status_code}): {res_resp.text[:240]}"
            )
        res_json: dict[str, Any] = res_resp.json()

        blocks: list[dict[str, Any]] = []
        block_bboxes: dict[str, list[float]] = {}
        for doc in res_json.get("documents") or []:
            for p_obj in doc.get("pages") or []:
                for blk in p_obj.get("blocks") or []:
                    if not isinstance(blk, dict):
                        continue
                    text = str(blk.get("text") or "").strip()
                    if not text:
                        continue
                    bid = str(blk.get("block_id") or f"b{len(blocks) + 1}")
                    bn = blk.get("bbox_norm")
                    if isinstance(bn, (list, tuple)) and len(bn) == 4:
                        try:
                            clean_bn = [max(0.0, min(1.0, float(v))) for v in bn]
                            block_bboxes[bid] = clean_bn
                        except (TypeError, ValueError):
                            clean_bn = None
                    else:
                        clean_bn = None
                    # Split multi-line label blocks (e.g., stacked header/checkbox labels)
                    # into individual line-level virtual blocks with proportional vertical spans
                    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
                    if len(lines) > 1 and clean_bn is not None:
                        bx1, by1, bx2, by2 = clean_bn
                        span_h = (by2 - by1) / len(lines)
                        for l_idx, ln_text in enumerate(lines, start=1):
                            sub_id = f"{bid}_l{l_idx}"
                            sub_bn = [
                                round(bx1, 4),
                                round(by1 + (l_idx - 1) * span_h, 4),
                                round(bx2, 4),
                                round(by1 + l_idx * span_h, 4),
                            ]
                            block_bboxes[sub_id] = sub_bn
                            blocks.append(
                                {
                                    "block_id": sub_id,
                                    "text": ln_text,
                                    "bbox_norm": sub_bn,
                                }
                            )
                    else:
                        blocks.append(
                            {
                                "block_id": bid,
                                "text": text,
                                "bbox_norm": clean_bn,
                            }
                        )

        if not blocks:
            raise RuntimeError("Sarvam Vision detected no readable text on this form.")

        # 3b. Detect REAL horizontal blank underlines directly from image pixels
        try:
            blank_lines = _detect_blank_lines(image_bytes)
        except Exception:
            blank_lines = []
        blank_map: dict[str, list[float]] = {
            item["blank_id"]: item["bbox_norm"] for item in blank_lines
        }

        # 4. Ask sarvam-105b to match fields to real detected blank lines & labels
        sys_prompt = (
            "You are FormSathi's generic form-schema extractor. You are given:\n"
            "- `blocks`: OCR text blocks (`block_id`, `text`, `bbox_norm` [x1, y1, x2, y2] in 0..1).\n"
            "- `blank_lines`: REAL detected horizontal underline blanks (`blank_id`, `bbox_norm`).\n\n"
            "Identify EVERY fillable blank, labeled input, checkbox, radio group, and signature line "
            "on the page. Do NOT skip ANY field — including fields embedded mid-sentence (such as "
            "\"Mother's Name\" / \"My mother's name is ___\") or fields whose blank wraps onto the "
            "line immediately below the label.\n"
            "GENERIC PLACEMENT RULES (NEVER guess coordinates or count lines sequentially!):\n"
            "1. Match each underline field strictly by `(x, y)` coordinate proximity:\n"
            "   - Compare `blank_line.bbox_norm` vertical position (`y1..y2`) against the label's `block.bbox_norm`.\n"
            "   - First look for a `blank_line` on the SAME `y` row to the RIGHT of the label phrase.\n"
            "   - If none is on the right on that row, look for a `blank_line` on the SAME `y` row to the LEFT of the label.\n"
            "   - If a label ends a sentence/line (e.g., ends with ':', 'is', 'of', or 'reason:'), its blank may be the `blank_line` immediately BELOW it (slightly larger `y`).\n"
            "   - If a `blank_line` starts at the left margin on the very next row directly after a `blank_line` that ended at the right margin (with NO new field label/prompt before it), treat it as a continuation of that previous field — do NOT create a separate field for it.\n"
            "   - Assign the full-width blank below a sentence ending with ':' (like a reason line) strictly to that label — never leave a blank unclaimed between two fields or steal another field's blank.\n"
            "   - Set `blank_id` to that exact `blank_line` ID and `placement`: \"blank_line\".\n"
            "   - Each `blank_id` must be assigned to at most ONE field.\n"
            "2. For `signature` fields: set `blank_id`: null, `block_id` to the signature label's block, "
            "and `placement`: \"above_label\".\n"
            "3. For `checkbox` / `radio` option groups (e.g. a heading followed by selectable options "
            "like Male / Female, Residence / No-Residence, Single / Married / Divorced / Other): "
            "return ONE field per group with `type`: \"radio\" (or \"checkbox\"), populate `options` "
            "with every option label, set `blank_id`: null, `block_id` to the group heading block, "
            "and `placement`: \"option_group\".\n"
            "4. For short colon/header labels with NO underline anywhere nearby: "
            "set `blank_id`: null, `block_id` to that specific line's block, and `placement`: \"right_of_label\".\n"
            "5. If TWO `Name:` labels appear side-by-side beneath signature sections "
            "(left column under applicant/candidate signature, right column under parent/guardian signature), "
            "ALWAYS return BOTH as separate fields: label the LEFT one \"Candidate Name\" and "
            "the RIGHT one \"Guardian Name\", both with `placement`: \"right_of_label\".\n"
            "Do NOT invent fields not on the page. Do NOT include headings, instructions, or legal text.\n"
            "For `type`, use only: text, date, number, checkbox, radio, signature.\n"
            "Return ONLY valid JSON:\n"
            '{"fields": [{"label": "...", "type": "text", "options": [], "required": false, '
            '"blank_id": "line_1", "block_id": "p1-b1", "placement": "blank_line"}]}'
        )
        usr_prompt = json.dumps(
            {"page": page, "blocks": blocks, "blank_lines": blank_lines},
            ensure_ascii=False,
        )

        detected: _DetectedVisionFieldList | None = None
        last_err: Exception | None = None
        max_tokens = 16000
        # Fast first pass with "none" (~5s); row-major sort, wrap filter, and y-guard
        # handle alignment deterministically. Retry escalates max_tokens / reasoning if needed.
        reasoning_effort: Literal["none", "low", "medium"] = "none"
        for attempt in range(3):
            try:
                raw = await self._chat_json(
                    sys_prompt,
                    usr_prompt,
                    temperature=0.1,
                    max_tokens=max_tokens,
                    reasoning_effort=reasoning_effort,  # type: ignore[arg-type]
                )
                detected = _DetectedVisionFieldList.model_validate_json(_strip_json_fences(raw))
                break
            except TruncatedLLMResponseError as exc:
                last_err = exc
                max_tokens = min(MAX_TOKEN_CAP, max_tokens * 2)
            except Exception as exc:
                last_err = exc
                reasoning_effort = "low"

        if detected is None or not detected.fields:
            raise RuntimeError(
                f"Could not extract form fields from Vision blocks: {last_err or 'empty result'}"
            )

        parsed: list[FormField] = []
        valid_types = {t.value for t in FieldType}
        used_blanks: set[str] = set()
        for idx, item in enumerate(detected.fields, start=1):
            raw_type = item.type.strip().lower()
            field_type = FieldType(raw_type) if raw_type in valid_types else FieldType.TEXT
            # Ignore hallucinated signature fields attached to long legal disclaimer paragraphs
            if field_type == FieldType.SIGNATURE and len(item.label.strip()) > 60:
                continue
            placement = (item.placement or "").strip().lower()
            lbl_box = block_bboxes.get(item.block_id) if item.block_id else None
            raw_box: list[float] | None = None
            used_synthetic = False

            if field_type == FieldType.SIGNATURE and lbl_box:
                # If a real drawn signature box sits right beside the label, stamp INSIDE it
                lx1, ly1, lx2, ly2 = lbl_box
                matched_sig_bid: str | None = None
                for bid_k, bbox_k in blank_map.items():
                    if bid_k in used_blanks:
                        continue
                    b_cy = (bbox_k[1] + bbox_k[3]) / 2.0
                    if ly1 - 0.03 <= b_cy <= ly2 + 0.03 and bbox_k[0] >= lx2 - 0.02:
                        matched_sig_bid = bid_k
                        break
                if matched_sig_bid is not None:
                    raw_box = blank_map[matched_sig_bid]
                    used_blanks.add(matched_sig_bid)
                else:
                    # Strictly ABOVE signature label at natural full signature height
                    sig_w = max(0.18, min(0.26, (lx2 - lx1) * 1.15))
                    sy2 = max(0.06, ly1 - 0.008)
                    sy1 = max(0.01, sy2 - 0.062)
                    sx1 = max(0.03, min(0.95 - sig_w, lx1))
                    raw_box = [sx1, sy1, sx1 + sig_w, sy2]
            elif item.blank_id and item.blank_id in blank_map and item.blank_id not in used_blanks:
                candidate_id = item.blank_id
                cand_box = blank_map[candidate_id]
                # Guard against off-by-one shifts: a field's blank can never sit far above
                # or far below its own text label block. If it does, snap to the nearest
                # unused blank line on the same row or immediately below the label.
                if lbl_box is not None:
                    ly1, ly2 = lbl_box[1], lbl_box[3]
                    cy = (cand_box[1] + cand_box[3]) / 2.0
                    if cy < ly1 - 0.04 or cy > ly2 + 0.11:
                        best_id: str | None = None
                        best_dist = 1e9
                        for bid_k, bbox_k in blank_map.items():
                            if bid_k in used_blanks:
                                continue
                            b_cy = (bbox_k[1] + bbox_k[3]) / 2.0
                            if ly1 - 0.03 <= b_cy <= ly2 + 0.11:
                                dist = abs(b_cy - ((ly1 + ly2) / 2.0))
                                if dist < best_dist:
                                    best_dist = dist
                                    best_id = bid_k
                        if best_id is not None:
                            candidate_id = best_id
                            cand_box = blank_map[best_id]
                raw_box = cand_box
                used_blanks.add(candidate_id)
            elif placement == "option_group" and lbl_box:
                # Option groups (checkbox/radio) do not have a single text-input box on the right
                raw_box = None
            elif lbl_box and placement in ("right_of_label", "blank_line", ""):
                # Before inventing a synthetic right_of_label box, snap to an unused REAL
                # detected box/underline on the same row (right of label) or directly below it.
                lx1, ly1, lx2, ly2 = lbl_box
                matched_unused: str | None = None
                best_score = 1e9
                for bid_k, bbox_k in blank_map.items():
                    if bid_k in used_blanks:
                        continue
                    bx1, by1, bx2, by2 = bbox_k
                    b_cy = (by1 + by2) / 2.0
                    # Case 1: box/underline directly BELOW the label (stacked boxed forms)
                    if -0.01 <= (by1 - ly2) <= 0.055 and bx1 <= lx2 + 0.15 and bx2 >= lx1 - 0.05:
                        score = abs(by1 - ly2)
                        if score < best_score:
                            best_score = score
                            matched_unused = bid_k
                    # Case 2: box/underline on the SAME row to the RIGHT (e.g. "Date: ______")
                    elif (ly1 - 0.03) <= b_cy <= (ly2 + 0.03) and bx1 >= lx1:
                        score = abs(bx1 - lx2) + 0.02
                        if score < best_score:
                            best_score = score
                            matched_unused = bid_k
                if matched_unused is not None:
                    raw_box = blank_map[matched_unused]
                    used_blanks.add(matched_unused)
                elif placement == "right_of_label":
                    rx1 = min(0.84, lx2 + 0.012)
                    rx2 = min(0.96, rx1 + 0.22)
                    raw_box = [rx1, ly1, rx2, ly2]
                    used_synthetic = True
                elif item.bbox and len(item.bbox) == 4:
                    raw_box = item.bbox
                else:
                    rx1 = min(0.84, lx2 + 0.012)
                    rx2 = min(0.96, rx1 + 0.22)
                    raw_box = [rx1, ly1, rx2, ly2]
                    used_synthetic = True
            elif placement == "left_of_label" and lbl_box:
                lx1, ly1, _lx2, ly2 = lbl_box
                rx2 = max(0.08, lx1 - 0.012)
                rx1 = max(0.03, rx2 - 0.22)
                raw_box = [rx1, ly1, rx2, ly2]
            elif item.bbox and len(item.bbox) == 4:
                raw_box = item.bbox
            elif lbl_box:
                # Safe default: to the right of the label rather than scribbling over it
                _lx1, ly1, lx2, ly2 = lbl_box
                rx1 = min(0.84, lx2 + 0.012)
                rx2 = min(0.96, rx1 + 0.22)
                raw_box = [rx1, ly1, rx2, ly2]
            bbox: BoundingBox | None = None
            if isinstance(raw_box, (list, tuple)) and len(raw_box) == 4:
                try:
                    x1, y1, x2, y2 = (max(0.0, min(1.0, float(v))) for v in raw_box)
                    if x2 > x1 and y2 > y1:
                        bbox = BoundingBox(
                            x1=round(x1, 4),
                            y1=round(y1, 4),
                            x2=round(x2, 4),
                            y2=round(y2, 4),
                            page=page,
                        )
                except (TypeError, ValueError):
                    bbox = None

            # Skip stray synthetic fallback boxes that land directly over another printed
            # label block on the same row (e.g. duplicate "Date:" overlapping "Applicant Signature:").
            if used_synthetic and bbox is not None:
                cur_cy = (bbox.y1 + bbox.y2) / 2.0
                hits_other_label = any(
                    bid_o != item.block_id
                    and abs(((ob[1] + ob[3]) / 2.0) - cur_cy) < 0.035
                    and ob[0] < bbox.x2 - 0.01
                    and ob[2] > bbox.x1 + 0.01
                    for bid_o, ob in block_bboxes.items()
                )
                if hits_other_label:
                    continue

            # Deduplicate identical labels emitted twice on the same row and column
            # (never collide a left-column label with a right-column label like Name: | Name:).
            norm_lbl = re.sub(r"[^a-z0-9]+", "", item.label.lower())
            if norm_lbl and bbox is not None:
                cur_cy = (bbox.y1 + bbox.y2) / 2.0
                y_tol = 0.10 if field_type == FieldType.SIGNATURE else 0.05
                if any(
                    existing.bbox is not None
                    and abs(((existing.bbox.y1 + existing.bbox.y2) / 2.0) - cur_cy) < y_tol
                    and abs(existing.bbox.x1 - bbox.x1) < 0.25
                    and (
                        re.sub(r"[^a-z0-9]+", "", existing.label.lower()) == norm_lbl
                        or (used_synthetic and existing.type == field_type == FieldType.DATE)
                    )
                    for existing in parsed
                ):
                    continue

            slug = re.sub(r"[^a-z0-9]+", "_", item.label.lower()).strip("_") or f"field_{idx}"
            target_ref = f"{slug}_p{page}_{idx}"
            parsed.append(
                FormField(
                    id=f"vision_p{page}_{idx}",
                    label=item.label.strip(),
                    type=field_type,
                    options=[str(o) for o in item.options if str(o).strip()],
                    required=bool(item.required),
                    target_ref=target_ref,
                    bbox=bbox,
                    value=None,
                    confidence=0.0,
                    source=FieldSource.MISSING,
                    is_reusable=any(
                        k in item.label.lower()
                        for k in (
                            "name",
                            "roll",
                            "application",
                            "phone",
                            "mobile",
                            "email",
                            "address",
                            "blood",
                            "emergency",
                            "institute",
                            "branch",
                        )
                    ),
                )
            )

        # Deterministic safety net: if the LLM skipped a clearly printed "Mother's Name"
        # prompt (e.g. "My mother's name is ___") leaving an unused blank right below it,
        # recover that field anchored directly to the exact unused blank_line.
        has_mothers_name = any("mother" in f.label.lower() for f in parsed)
        if not has_mothers_name:
            for blk in blocks:
                blk_text = str(blk.get("text") or "")
                blk_box = blk.get("bbox_norm")
                if not blk_box or not re.search(r"mother'?s?\s+name", blk_text, re.IGNORECASE):
                    continue
                ly1, ly2 = float(blk_box[1]), float(blk_box[3])
                best_bid: str | None = None
                best_dist = 1e9
                for bid_k, bbox_k in blank_map.items():
                    if bid_k in used_blanks:
                        continue
                    b_cy = (bbox_k[1] + bbox_k[3]) / 2.0
                    if ly1 - 0.03 <= b_cy <= ly2 + 0.10:
                        dist = abs(b_cy - ly2)
                        if dist < best_dist:
                            best_dist = dist
                            best_bid = bid_k
                if best_bid is not None:
                    x1, y1, x2, y2 = blank_map[best_bid]
                    used_blanks.add(best_bid)
                    next_idx = len(parsed) + 1
                    parsed.append(
                        FormField(
                            id=f"vision_p{page}_{next_idx}",
                            label="Mother's Name",
                            type=FieldType.TEXT,
                            required=False,
                            target_ref=f"mothers_name_p{page}_{next_idx}",
                            bbox=BoundingBox(
                                x1=round(x1, 4),
                                y1=round(y1, 4),
                                x2=round(x2, 4),
                                y2=round(y2, 4),
                                page=page,
                            ),
                            value=None,
                            confidence=0.0,
                            source=FieldSource.MISSING,
                            is_reusable=True,
                        )
                    )
                    break

        # Deterministic safety net for side-by-side "Name:" labels under signature lines
        # (LEFT = Candidate Name, RIGHT = Guardian Name) when the LLM drops either one.
        for blk in blocks:
            blk_text = str(blk.get("text") or "").strip()
            blk_box = blk.get("bbox_norm")
            if not blk_box or not re.match(r"^name\s*:?\s*$", blk_text, re.IGNORECASE):
                continue
            lx1, ly1, lx2, ly2 = (float(v) for v in blk_box)
            if ly1 < 0.60:
                continue
            is_left = lx1 < 0.45
            target_label = "Candidate Name (Applicant)" if is_left else "Guardian Name (Parent)"
            target_ref_prefix = "candidate_name_sig" if is_left else "guardian_name_sig"
            b_cy = (ly1 + ly2) / 2.0
            already_present = any(
                f.bbox is not None
                and abs(((f.bbox.y1 + f.bbox.y2) / 2.0) - b_cy) < 0.04
                and ((f.bbox.x1 < 0.45) == is_left)
                and "name" in f.label.lower()
                for f in parsed
            )
            if already_present:
                continue
            rx1 = min(0.88, lx2 + 0.012)
            rx2 = min(0.46 if is_left else 0.94, rx1 + 0.22)
            if rx2 <= rx1 + 0.03:
                rx2 = min(0.95, rx1 + 0.16)
            next_idx = len(parsed) + 1
            parsed.append(
                FormField(
                    id=f"vision_p{page}_{next_idx}",
                    label=target_label,
                    type=FieldType.TEXT,
                    required=False,
                    target_ref=f"{target_ref_prefix}_p{page}_{next_idx}",
                    bbox=BoundingBox(
                        x1=round(rx1, 4),
                        y1=round(ly1, 4),
                        x2=round(rx2, 4),
                        y2=round(ly2, 4),
                        page=page,
                    ),
                    value=None,
                    confidence=0.0,
                    source=FieldSource.MISSING,
                    is_reusable=True,
                )
            )

        # Deterministic safety net for "Date & Place:" / standalone "Date:" near the bottom
        # when the LLM skips it.
        for blk in blocks:
            blk_text = str(blk.get("text") or "").strip()
            blk_box = blk.get("bbox_norm")
            if not blk_box:
                continue
            is_date_place = bool(re.match(r"^date\s*(?:&|and|/)\s*place\s*:?\s*$", blk_text, re.IGNORECASE))
            is_plain_date = bool(re.match(r"^date\s*:?\s*$", blk_text, re.IGNORECASE))
            if not (is_date_place or is_plain_date):
                continue
            lx1, ly1, lx2, ly2 = (float(v) for v in blk_box)
            if ly1 < 0.60:
                continue
            b_cy = (ly1 + ly2) / 2.0
            already_present = any(
                f.bbox is not None
                and abs(((f.bbox.y1 + f.bbox.y2) / 2.0) - b_cy) < 0.04
                and "date" in f.label.lower()
                for f in parsed
            )
            if already_present:
                continue
            rx1 = min(0.88, lx2 + 0.012)
            rx2 = min(0.46 if lx1 < 0.45 else 0.94, rx1 + 0.24)
            if rx2 <= rx1 + 0.03:
                rx2 = min(0.95, rx1 + 0.18)
            next_idx = len(parsed) + 1
            parsed.append(
                FormField(
                    id=f"vision_p{page}_{next_idx}",
                    label="Date & Place" if is_date_place else "Date",
                    type=FieldType.TEXT if is_date_place else FieldType.DATE,
                    required=False,
                    target_ref=f"{'date_place' if is_date_place else 'date'}_p{page}_{next_idx}",
                    bbox=BoundingBox(
                        x1=round(rx1, 4),
                        y1=round(ly1, 4),
                        x2=round(rx2, 4),
                        y2=round(ly2, 4),
                        page=page,
                    ),
                    value=None,
                    confidence=0.0,
                    source=FieldSource.MISSING,
                    is_reusable=False,
                )
            )

        return parsed

    async def transcribe_audio(
        self,
        audio_bytes: bytes,
        filename: str = "voice.webm",
    ) -> tuple[str, str]:
        """Transcribe audio via Saaras v4 (`POST /speech-to-text`).

        Args:
            audio_bytes: Raw recorded audio clip bytes.
            filename: Clip filename used to infer audio MIME type (`webm`/`wav`/`mp3`/`m4a`).

        What it does:
            Sends `multipart/form-data` audio with `model="saaras:v4"` to Sarvam STT
            and reads back the transcript plus detected BCP-47 language code.

        Returns:
            Tuple `(transcript, detected_language_code)` (e.g., `("...", "hi-IN")`).

        Edge cases covered:
            - In `mock_mode`, returns a realistic Hinglish sample and `"hi-IN"`.
            - Defaults unknown extensions to `audio/webm` and missing language to `"en-IN"`.
        """
        if self.mock_mode:
            return (
                "Mera naam Aarav Sharma hai, roll number 22CS104, emergency contact 9876543210, room type Single",
                "hi-IN",
            )

        if len(audio_bytes) < 500:
            raise ValueError("Recording was too short or empty. Please speak for at least 1 second.")

        try:
            from pathlib import Path
            ext = Path(filename).suffix or ".webm"
            dbg_path = Path(__file__).resolve().parents[2] / "tmp" / f"last_voice{ext}"
            dbg_path.parent.mkdir(parents=True, exist_ok=True)
            dbg_path.write_bytes(audio_bytes)
            print(f"[VOICE DEBUG] saved {dbg_path} ({len(audio_bytes)} bytes)", flush=True)
        except Exception:
            pass

        content_type = "audio/webm"
        lower = filename.lower()
        if lower.endswith(".wav"):
            content_type = "audio/wav"
        elif lower.endswith(".mp3"):
            content_type = "audio/mpeg"
        elif lower.endswith(".m4a"):
            content_type = "audio/mp4"
        elif lower.endswith(".ogg") or lower.endswith(".opus"):
            content_type = "audio/ogg"
        elif lower.endswith(".flac"):
            content_type = "audio/flac"

        client = _get_http_client()
        resp = await client.post(
            f"{SARVAM_BASE_URL}/speech-to-text",
            headers=self._headers(json_content=False),
            files={"file": (filename, audio_bytes, content_type)},
            data={"model": "saaras:v4"},
        )
        if resp.status_code >= 400:
            detail = resp.text[:300]
            try:
                err_json = resp.json()
                err_obj = err_json.get("error")
                if isinstance(err_obj, dict) and err_obj.get("message"):
                    detail = str(err_obj["message"])
                elif err_json.get("detail"):
                    detail = str(err_json["detail"])
            except Exception:
                pass
            logger.warning("Sarvam STT error %d for %s (%d bytes): %s", resp.status_code, filename, len(audio_bytes), detail)
            raise ValueError(f"Speech recognition failed ({resp.status_code}): {detail}")

        data = resp.json()
        transcript = str(data.get("transcript") or "").strip()
        lang_code = str(data.get("language_code") or "en-IN")
        print(
            f"[VOICE DEBUG] STT bytes={len(audio_bytes)} file={filename} "
            f"lang={lang_code} prob={data.get('language_probability')} "
            f"transcript={transcript!r}",
            flush=True,
        )
        return transcript, lang_code

    async def _chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.1,
        max_tokens: int = 4000,
        reasoning_effort: Literal["low", "medium"] = "low",
    ) -> str:
        """Send a chat completion request to `sarvam-105b` and enforce non-truncated output.

        Args:
            system_prompt: System instruction string.
            user_prompt: User/data prompt string.
            temperature: Sampling temperature.
            max_tokens: Output + reasoning token budget for this request.
            reasoning_effort: `"low"` or `"medium"` effort passed to `sarvam-105b`.

        What it does:
            Calls `POST /v2/chat/completions` with timeout protection, inspects
            `finish_reason` and `message.content`, and ensures the response is complete.

        Returns:
            Non-empty `message.content` string.

        Edge cases covered:
            - Raises `TruncatedLLMResponseError` when `finish_reason == "length"`.
            - Raises `TruncatedLLMResponseError` when `sarvam-105b` exhausts tokens on
              `reasoning_content` and leaves `content` empty/`None`.
        """
        client = _get_http_client()
        resp = await client.post(
            f"{SARVAM_BASE_URL}/v2/chat/completions",
            headers=self._headers(json_content=True),
            json={
                "model": "sarvam-105b",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temperature,
                "max_tokens": max_tokens,
                "reasoning_effort": reasoning_effort,
            },
            timeout=httpx.Timeout(90.0, connect=10.0),
        )
        resp.raise_for_status()
        data = resp.json()
        choice = data["choices"][0]
        finish_reason = choice.get("finish_reason")
        content = choice.get("message", {}).get("content")
        if finish_reason == "length":
            raise TruncatedLLMResponseError(
                f"LLM response truncated at max_tokens={max_tokens} (finish_reason='length')."
            )
        if not content or not str(content).strip():
            raise TruncatedLLMResponseError(
                f"LLM returned empty content at max_tokens={max_tokens}."
            )
        return str(content)

    async def extract_fields_from_text(
        self,
        transcript: str,
        schema: CanonicalFormSchema,
        vault_data: dict[str, str],
        detected_language: str | None = None,
        available_signatures: list[dict[str, str]] | None = None,
    ) -> RambleExtractionResult:
        """Extract multiple fields from a messy transcript using Sarvam 105B (Ramble Mode).

        Args:
            transcript: Spoken/typed text in English, Hinglish, or a regional language.
            schema: Current `CanonicalFormSchema` whose fields should be matched.
            vault_data: Key/value hints from the user's Profile Vault.
            detected_language: Optional BCP-47 language code from Saaras v4.

        What it does:
            Chooses an adaptive `(reasoning_effort, max_tokens)` budget, injects
            `today_date` for relative-date resolution, sends compact sparse field
            descriptors, validates the JSON with Pydantic v2, and performs at most
            1 smart retry (`MAX_LLM_ATTEMPTS=2`):
            - On truncation: doubles `max_tokens` (capped at `16000`) and drops `source_snippet`.
            - On validation error: escalates `reasoning_effort` (`low` -> `medium`) and
              appends the validation error.

        Returns:
            Validated `RambleExtractionResult` with `updates`, `agent_reply` (mirrored
            in the user's language), `needs_followup`, and `used_fallback`.

        Edge cases covered:
            - Sparse updates avoid echoing unmentioned fields on 25+ field forms.
            - Self-corrections pick the latest value; ambiguity lowers confidence `< 0.75`.
            - Never silently downgrades: logs warnings and sets `used_fallback=True` if
              both live attempts fail.
        """
        lang = detected_language or _detect_language_mock(transcript)
        if self.mock_mode:
            return _mock_ramble_extract(transcript, schema, lang)

        # Slim field descriptors for /voice:
        # - Never send SIGNATURE fields (voice cannot fill signatures).
        # - On forms with <=15 non-signature fields, send all with compact `current_value`
        #   so implicit overwrites (e.g. "emergency contact 9876... daal do") work seamlessly.
        # - On >15 field forms, send ONLY empty or low-confidence (<0.75) fields unless
        #   correction/update intent is detected, shrinking input tokens & latency.
        has_correction_intent = bool(
            re.search(
                r"\b(change|update|nahi|instead|actually|sorry|galat|correct|replace|edit|badal|wrong|fix|kar\s+do)\b",
                transcript.lower(),
            )
        )
        non_sig_fields = [f for f in schema.fields if f.type != FieldType.SIGNATURE]
        include_filled = has_correction_intent or len(non_sig_fields) <= 15
        candidate_fields = (
            non_sig_fields
            if include_filled
            else [
                f
                for f in non_sig_fields
                if f.value is None or str(f.value).strip() == "" or f.confidence < 0.75
            ]
        )
        # Fallback if every field is filled & high-confidence (still let user confirm/update)
        if not candidate_fields:
            candidate_fields = non_sig_fields

        fields_desc = [
            {
                "field_id": f.id,
                "label": f.label,
                "type": f.type.value,
                **({"options": f.options} if f.options else {}),
                **(
                    {"current_value": f.value}
                    if include_filled and f.value is not None and str(f.value).strip() != ""
                    else {}
                ),
            }
            for f in candidate_fields
        ]
        sig_fields = [f for f in schema.fields if f.type == FieldType.SIGNATURE]
        sig_hints = available_signatures or []
        include_sig_fields = bool(sig_fields and sig_hints)
        if include_sig_fields:
            fields_desc.extend(
                {"field_id": f.id, "label": f.label, "type": "signature"}
                for f in sig_fields
            )
        # Only pass vault hints that are not already filled on the form
        already_filled_keys = {
            f.target_ref.lower().replace(" ", "_")
            for f in non_sig_fields
            if f.value is not None and str(f.value).strip() != ""
        }
        already_filled_labels = [
            f.label
            for f in non_sig_fields
            if f.value is not None and str(f.value).strip() != "" and f.confidence >= 0.75
        ]
        still_missing_labels = [
            f.label
            for f in non_sig_fields
            if f.value is None or str(f.value).strip() == "" or f.confidence < 0.75
        ]
        slim_vault = {k: v for k, v in vault_data.items() if k.lower() not in already_filled_keys}
        today = date.today()
        system_prompt = (
            "You are FormSathi's strict form-filling extraction engine. "
            "SCOPE GUARDRAIL (MANDATORY): You ONLY help the user fill the provided form. "
            "If the user's message is off-topic or unrelated to filling the form (e.g., food/lunch, "
            "jokes, weather, coding, trivia, casual chat), DO NOT answer the off-topic question — "
            "return updates: [], needs_followup: true, and politely redirect in reply_language back "
            "to filling the remaining_missing_fields.\n"
            "Given a messy voice transcript in English, Hinglish, or any Indian language, "
            "extract ONLY the fields explicitly mentioned in the transcript (sparse updates — "
            "do NOT echo unmentioned fields). "
            "FILLED-STATE TRACKING (MANDATORY): Fields in already_filled_fields are ALREADY filled — "
            "NEVER ask the user for them again. After applying your current updates, check which "
            "items in remaining_missing_fields are still unfilled. "
            "Only ask for those still-unfilled items. If ALL fields are now filled after your "
            "updates, set needs_followup: false and reply briefly in reply_language that all "
            "fields are filled and ready to review & approve.\n"
            "FORM VALUE LANGUAGE: By default, normalize all extracted form values into crisp, "
            "formal English suitable for official paperwork (dates as DD/MM/YYYY, resolving "
            "relative dates using today_date). HOWEVER, if the user explicitly says to fill the "
            "form in a specific language (e.g., 'fill in Hindi', 'Tamil me bharo'), write the "
            "extracted form values in THAT requested language instead of English. "
            "If the user self-corrects, choose the latest value; if a detail is genuinely "
            "ambiguous or conflicting, lower confidence below 0.75 so HITL flags it. "
            "SIGNATURE SWITCHING: If `available_signatures` is provided and the user asks to "
            "use a specific saved signature (e.g., 'use Father's signature' or 'put My Signature "
            "on parent signature'), return that signature field's `field_id` with value "
            "`SIGNATURE_ID:<exact id>`.\n"
            "VAULT SAVING: If the user asks to save/add/remember any field and its value in their "
            "Profile Vault (e.g., 'save my blood group O+ to vault', 'add branch ECE to my vault', "
            "'isey vault me save kar do'), include it in `save_to_vault` as "
            '`[{"key": "snake_case_key", "label": "Human Label", "value": "..."}]` '
            "(and also update the matching field in `updates` if present on this form). "
            "Otherwise return `save_to_vault: []`.\n"
            "Reply with ONLY valid JSON matching this schema:\n"
            '{"updates": [{"field_id": "...", "value": "... or true/false", '
            '"confidence": 0.0-1.0, "source_snippet": "..."}], '
            '"save_to_vault": [], '
            '"agent_reply": "short helpful follow-up in reply_language ONLY about the form", '
            '"needs_followup": true/false}'
        )
        reply_label, _ = resolve_language(lang)
        base_user_prompt = json.dumps(
            {
                "today_date": today.isoformat(),
                "today_weekday": today.strftime("%A"),
                "reply_language": reply_label,
                "transcript": transcript,
                "already_filled_fields": already_filled_labels,
                "remaining_missing_fields": still_missing_labels,
                "vault_hints": slim_vault,
                **({"available_signatures": sig_hints} if include_sig_fields else {}),
                "form_fields": fields_desc,
            },
            ensure_ascii=False,
        )

        reasoning_effort, max_tokens = _choose_llm_budget(transcript, schema)
        prompt = base_user_prompt
        last_err: Exception | None = None

        for attempt in range(MAX_LLM_ATTEMPTS):
            try:
                raw = await self._chat_json(
                    system_prompt,
                    prompt,
                    temperature=0.1,
                    max_tokens=max_tokens,
                    reasoning_effort=reasoning_effort,
                )
                cleaned = _strip_json_fences(raw)
                return RambleExtractionResult.model_validate_json(cleaned)
            except TruncatedLLMResponseError as exc:
                last_err = exc
                logger.warning(
                    "Attempt %d/%d truncated (%s); escalating max_tokens.",
                    attempt + 1,
                    MAX_LLM_ATTEMPTS,
                    exc,
                )
                max_tokens = min(MAX_TOKEN_CAP, max_tokens * 2)
                prompt = (
                    f"{base_user_prompt}\n\n"
                    "PREVIOUS RESPONSE WAS TRUNCATED. Omit 'source_snippet' to keep JSON compact "
                    "and return ONLY mentioned fields."
                )
            except (ValidationError, ValueError, KeyError, httpx.HTTPError) as exc:
                last_err = exc
                logger.warning(
                    "Attempt %d/%d failed validation (%s); escalating reasoning_effort.",
                    attempt + 1,
                    MAX_LLM_ATTEMPTS,
                    exc,
                )
                if reasoning_effort == "low":
                    reasoning_effort = "medium"
                max_tokens = max(max_tokens, 12000)
                prompt = (
                    f"{base_user_prompt}\n\n"
                    f"PREVIOUS OUTPUT FAILED VALIDATION: {exc}. "
                    "Return ONLY valid JSON matching the exact schema."
                )

        logger.warning(
            "Sarvam 105B extraction failed after %d attempts (%s); falling back to local mock.",
            MAX_LLM_ATTEMPTS,
            last_err,
        )
        fallback = _mock_ramble_extract(transcript, schema, lang)
        fallback.used_fallback = True
        return fallback

    async def explain_field_with_meta(
        self,
        field_label: str,
        field_type: str,
        context_hint: str = "",
        language_code: str | None = None,
    ) -> tuple[str, bool]:
        """Explain bureaucratic form jargon and report whether fallback text was used.

        Returns:
            Tuple `(explanation, used_fallback)` so callers never cache mock/fallback text.
        """
        if self.mock_mode:
            return _JargonDictionary.lookup(field_label, field_type), True

        lang_label, _ = resolve_language(language_code)
        system_prompt = (
            "You are FormSathi's friendly Indian paperwork helper. "
            f"Explain the requested form field in 2 short sentences in {lang_label}: "
            "(1) what it means, and (2) where the user can find it."
        )
        user_prompt = (
            f"Form: {context_hint}\n"
            f"Field label: {field_label}\n"
            f"Field type: {field_type}"
        )
        max_tokens = 4096
        for attempt in range(MAX_LLM_ATTEMPTS):
            try:
                text = await self._chat_json(
                    system_prompt,
                    user_prompt,
                    temperature=0.3,
                    max_tokens=max_tokens,
                    reasoning_effort="none",
                )
                return text.strip(), False
            except TruncatedLLMResponseError:
                max_tokens = min(MAX_TOKEN_CAP, max_tokens * 2)
                logger.warning(
                    "explain_field attempt %d/%d truncated; bumping max_tokens to %d.",
                    attempt + 1,
                    MAX_LLM_ATTEMPTS,
                    max_tokens,
                )
            except Exception:
                break
        return _JargonDictionary.lookup(field_label, field_type), True

    async def explain_field(
        self,
        field_label: str,
        field_type: str,
        context_hint: str = "",
        language_code: str | None = None,
    ) -> str:
        """Explain bureaucratic form jargon in the user's preferred language via Sarvam 105B."""
        explanation, _ = await self.explain_field_with_meta(
            field_label=field_label,
            field_type=field_type,
            context_hint=context_hint,
            language_code=language_code,
        )
        return explanation

    async def synthesize_speech(
        self,
        text: str,
        language_code: str = "en-IN",
    ) -> bytes | None:
        """Synthesize voice reply via Bulbul TTS (`POST /text-to-speech`).

        Args:
            text: Short reply text to speak back to the user.
            language_code: BCP-47 language code (or `"hinglish"`, mapped to `"hi-IN"`).

        What it does:
            Calls `POST /text-to-speech` with `model="bulbul:v4-flash"` and decodes
            the first base64 WAV audio chunk returned in `audios`.

        Returns:
            Raw WAV bytes, or `None` in `mock_mode`, empty text, or on TTS error.

        Edge cases covered:
            - Maps `"hinglish"` and unknown codes safely to a valid Bulbul BCP-47 code.
            - Truncates input text to 2,400 chars (within REST API limit).
            - Returns `None` gracefully on HTTP errors so text responses still succeed.
        """
        if self.mock_mode or not text.strip():
            return None

        text_slice = text.strip()[:2400]
        _, tts_lang = resolve_language(language_code)

        cached_wav = get_cached_tts_audio(text_slice, tts_lang)
        if cached_wav is not None:
            return cached_wav

        try:
            client = _get_http_client()
            resp = await client.post(
                f"{SARVAM_BASE_URL}/text-to-speech",
                headers=self._headers(json_content=True),
                json={
                    "text": text_slice,
                    "target_language_code": tts_lang,
                    "model": "bulbul:v4-flash",
                    "speaker": "ishita_enhi_companion",
                    "pace": 1.0,
                    "speech_sample_rate": 22050,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            audios = data.get("audios") or []
            if audios:
                wav_bytes = base64.b64decode(audios[0])
                save_cached_tts_audio(text_slice, tts_lang, wav_bytes)
                return wav_bytes
        except Exception:
            return None
        return None


def get_sarvam_service() -> SarvamService:
    return SarvamService()
