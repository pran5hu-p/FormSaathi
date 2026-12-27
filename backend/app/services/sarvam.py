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

import base64
from datetime import date
import json
import logging
import os
import re
from typing import Any, Literal

import httpx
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
MAX_TOKEN_CAP = 24000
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


class RambleExtractionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    updates: list[ExtractedFieldUpdate] = Field(default_factory=list)
    agent_reply: str = "Got it! I have updated the matching fields."
    needs_followup: bool = False
    used_fallback: bool = False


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
        return "medium", 10000
    if field_count >= 11 or word_count > 35 or has_relative_date or has_conflict:
        return "medium", 6000
    return "low", 4000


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

    async def parse_form_image(self, image_bytes: bytes, page: int = 1) -> list[FormField]:
        """Parse a form image with Sarvam Vision (`doc-ai/v1/job/parse`).

        Args:
            image_bytes: PNG/JPG bytes of a single form page.
            page: 1-indexed page number assigned to returned `BoundingBox` entries.

        What it does:
            Uploads the image to Sarvam Document AI, extracts detected field labels,
            types, options, and normalized `[x1, y1, x2, y2]` bounding boxes into
            `FormField` objects.

        Returns:
            List of `FormField` items, or `[]` in `mock_mode` / when Vision fails so
            callers can fall back to stub fields.

        Edge cases covered:
            - Unknown field types safely default to `FieldType.TEXT`.
            - Invalid or inverted `bbox` arrays are skipped (`bbox=None`).
            - Network/HTTP errors return `[]` rather than crashing the upload flow.
        """
        if self.mock_mode:
            return []

        try:
            client = _get_http_client()
            files = {"file": (f"page_{page}.png", image_bytes, "image/png")}
            resp = await client.post(
                f"{SARVAM_BASE_URL}/doc-ai/v1/job/parse",
                headers=self._headers(json_content=False),
                files=files,
                data={"model": "sarvam-vision"},
            )
            if resp.status_code >= 400:
                return []
            payload: dict[str, Any] = resp.json()
        except Exception:
            return []

        # Map returned field entries if present in the Document AI payload
        raw_fields = payload.get("fields") or payload.get("elements") or []
        parsed: list[FormField] = []
        for idx, item in enumerate(raw_fields, start=1):
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or item.get("text") or "").strip()
            if not label:
                continue
            raw_type = str(item.get("type") or "text").lower()
            field_type = (
                FieldType(raw_type)
                if raw_type in {t.value for t in FieldType}
                else FieldType.TEXT
            )
            box = item.get("bbox")
            bbox = None
            if isinstance(box, (list, tuple)) and len(box) == 4:
                try:
                    x1, y1, x2, y2 = (max(0.0, min(1.0, float(v))) for v in box)
                    if x2 > x1 and y2 > y1:
                        bbox = BoundingBox(x1=x1, y1=y1, x2=x2, y2=y2, page=page)
                except (TypeError, ValueError):
                    bbox = None
            parsed.append(
                FormField(
                    id=f"vision_p{page}_{idx}",
                    label=label,
                    type=field_type,
                    options=[str(o) for o in item.get("options", [])],
                    required=bool(item.get("required", False)),
                    target_ref=f"vision_p{page}_{idx}",
                    bbox=bbox,
                    value=None,
                    confidence=0.0,
                    source=FieldSource.MISSING,
                    is_reusable=any(
                        k in label.lower()
                        for k in ("name", "roll", "phone", "mobile", "email", "address", "blood", "emergency")
                    ),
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
            "Reply with ONLY valid JSON matching this schema:\n"
            '{"updates": [{"field_id": "...", "value": "... or true/false", '
            '"confidence": 0.0-1.0, "source_snippet": "..."}], '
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
                max_tokens = max(max_tokens, 6000)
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
        max_tokens = 2048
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
