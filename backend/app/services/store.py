from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sqlite3
from typing import Any

from app.schemas.form import CanonicalFormSchema

BACKEND_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = BACKEND_ROOT / "data"
UPLOADS_DIR = BACKEND_ROOT / "tmp" / "uploads"
DB_PATH = DATA_DIR / "formsathi.db"
SIGNATURE_PATH = DATA_DIR / "signature.png"
TTS_CACHE_DIR = DATA_DIR / "tts_cache"
TTS_CACHE_MAX_FILES = 50

_STARTER_VAULT: list[tuple[str, str, str]] = [
    ("full_name", "Full Name", "Aarav Sharma"),
    ("roll_number", "Roll Number", "22CS104"),
    ("email", "Email Address", "aarav.sharma@college.edu"),
    ("phone", "Mobile Number", "9876543210"),
    ("blood_group", "Blood Group", "O+"),
]


def _ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)


def _connect() -> sqlite3.Connection:
    _ensure_dirs()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS forms (
            form_id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            content_type TEXT NOT NULL,
            source_type TEXT NOT NULL,
            file_path TEXT NOT NULL,
            schema_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS vault_entries (
            key TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS explanation_cache (
            cache_key TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            language TEXT NOT NULL,
            explanation TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    count = conn.execute("SELECT COUNT(*) FROM vault_entries").fetchone()[0]
    if count == 0:
        now = datetime.now(timezone.utc).isoformat()
        conn.executemany(
            "INSERT OR IGNORE INTO vault_entries (key, label, value, updated_at) VALUES (?, ?, ?, ?)",
            [(k, label, val, now) for k, label, val in _STARTER_VAULT],
        )
    conn.commit()
    return conn


def save_form_record(
    *,
    form_id: str,
    filename: str,
    content_type: str,
    file_bytes: bytes,
    schema: CanonicalFormSchema,
) -> Path:
    """Persist an uploaded form file on disk and store its schema metadata in SQLite.

    Args:
        form_id: Unique UUID identifying the form session.
        filename: Original uploaded filename.
        content_type: MIME type (`application/pdf`, `image/png`, `image/jpeg`).
        file_bytes: Raw bytes of the uploaded document.
        schema: Initial normalized `CanonicalFormSchema`.

    What it does:
        Ensures storage directories exist, writes raw bytes to `backend/tmp/uploads/`,
        and upserts the form record with serialized `schema_json` into `formsathi.db`.

    Returns:
        `Path` to the saved original file on disk.

    Edge cases covered:
        - Automatically creates missing `data/` and `tmp/uploads/` directories.
        - Uses `.bin` extension fallback if filename has no suffix.
    """
    _ensure_dirs()
    safe_ext = Path(filename).suffix.lower() or ".bin"
    stored_path = UPLOADS_DIR / f"{form_id}{safe_ext}"
    stored_path.write_bytes(file_bytes)

    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO forms
                (form_id, filename, content_type, source_type, file_path, schema_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                form_id,
                filename,
                content_type,
                schema.source_type,
                str(stored_path),
                schema.model_dump_json(),
                now,
            ),
        )
        conn.commit()
    return stored_path


def get_form_record(form_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM forms WHERE form_id = ?",
            (form_id,),
        ).fetchone()
    if row is None:
        return None
    return dict(row)


def update_form_schema(form_id: str, schema: CanonicalFormSchema) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE forms SET schema_json = ? WHERE form_id = ?",
            (schema.model_dump_json(), form_id),
        )
        conn.commit()


# --- Profile Vault ---


def list_vault_entries() -> list[dict[str, str]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT key, label, value, updated_at FROM vault_entries ORDER BY label ASC"
        ).fetchall()
    return [dict(row) for row in rows]


def get_vault_map() -> dict[str, str]:
    return {entry["key"]: entry["value"] for entry in list_vault_entries()}


def upsert_vault_entries(entries: list[dict[str, str]]) -> list[dict[str, str]]:
    """Insert or update reusable Profile Vault entries in SQLite.

    Args:
        entries: List of dicts containing `key`, optional `label`, and `value`.

    What it does:
        Normalizes keys (lowercase, underscores), derives a title-case label if missing,
        and performs `ON CONFLICT(key) DO UPDATE` with a UTC timestamp.

    Returns:
        Full updated list of Vault entries sorted alphabetically by `label`.

    Edge cases covered:
        - Skips entries whose normalized `key` is empty.
        - Trims leading/trailing whitespace from `key`, `label`, and `value`.
    """
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        for entry in entries:
            key = entry["key"].strip().lower().replace(" ", "_")
            if not key:
                continue
            label = entry.get("label", "").strip() or key.replace("_", " ").title()
            value = entry.get("value", "").strip()
            conn.execute(
                """
                INSERT INTO vault_entries (key, label, value, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    label = excluded.label,
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, label, value, now),
            )
        conn.commit()
    return list_vault_entries()


def delete_vault_entry(key: str) -> bool:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM vault_entries WHERE key = ?", (key,))
        conn.commit()
    return cur.rowcount > 0


# --- User Settings ---


def get_preferred_language() -> str:
    """Return the user's saved preferred language code (defaults to 'hinglish')."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT value FROM user_settings WHERE key = 'preferred_language'"
        ).fetchone()
    return str(row["value"]) if row else "hinglish"


def set_preferred_language(language_code: str) -> str:
    """Persist the user's preferred explanation/reply language in SQLite."""
    cleaned = language_code.strip() or "hinglish"
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO user_settings (key, value, updated_at)
            VALUES ('preferred_language', ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (cleaned, now),
        )
        conn.commit()
    return cleaned


# --- Signature ---


def signature_exists() -> bool:
    return SIGNATURE_PATH.exists() and SIGNATURE_PATH.stat().st_size > 0


def save_signature_png(png_bytes: bytes) -> Path:
    _ensure_dirs()
    SIGNATURE_PATH.write_bytes(png_bytes)
    return SIGNATURE_PATH


def get_signature_png() -> bytes | None:
    if not signature_exists():
        return None
    return SIGNATURE_PATH.read_bytes()


# --- Explanation Cache ---


def _explanation_cache_key(label: str, language: str) -> str:
    return f"{label.strip().lower()}::{language.strip().lower()}"


def get_cached_explanation(label: str, language: str) -> str | None:
    """Return a cached explanation for `(label, language)` from SQLite, or None."""
    key = _explanation_cache_key(label, language)
    with _connect() as conn:
        row = conn.execute(
            "SELECT explanation FROM explanation_cache WHERE cache_key = ?",
            (key,),
        ).fetchone()
    return str(row["explanation"]) if row else None


def save_cached_explanation(label: str, language: str, explanation: str) -> None:
    """Persist a non-fallback field explanation in SQLite `explanation_cache`."""
    cleaned = explanation.strip()
    if not cleaned:
        return
    key = _explanation_cache_key(label, language)
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO explanation_cache (cache_key, label, language, explanation, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                explanation = excluded.explanation,
                created_at = excluded.created_at
            """,
            (key, label.strip(), language.strip(), cleaned, now),
        )
        conn.commit()


# --- TTS Audio Cache ---


def _tts_cache_path(text: str, language_code: str) -> Path:
    digest = hashlib.sha256(
        f"{language_code.strip().lower()}::{text.strip()}".encode("utf-8")
    ).hexdigest()
    return TTS_CACHE_DIR / f"{digest}.wav"


def get_cached_tts_audio(text: str, language_code: str) -> bytes | None:
    """Return cached WAV bytes for `(text, language_code)` if present on disk."""
    path = _tts_cache_path(text, language_code)
    if not path.exists() or path.stat().st_size == 0:
        return None
    return path.read_bytes()


def save_cached_tts_audio(text: str, language_code: str, wav_bytes: bytes) -> Path | None:
    """Save WAV bytes to `tts_cache/` and prune oldest files beyond `TTS_CACHE_MAX_FILES`."""
    if not wav_bytes:
        return None
    TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _tts_cache_path(text, language_code)
    path.write_bytes(wav_bytes)

    wav_files = sorted(
        TTS_CACHE_DIR.glob("*.wav"),
        key=lambda p: p.stat().st_mtime,
    )
    overflow = len(wav_files) - TTS_CACHE_MAX_FILES
    if overflow > 0:
        for old_file in wav_files[:overflow]:
            try:
                old_file.unlink()
            except OSError:
                continue
    return path
