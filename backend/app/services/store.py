from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Any

from app.schemas.form import CanonicalFormSchema

BACKEND_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = BACKEND_ROOT / "data"
UPLOADS_DIR = BACKEND_ROOT / "tmp" / "uploads"
DB_PATH = DATA_DIR / "formsathi.db"
SIGNATURE_PATH = DATA_DIR / "signature.png"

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
