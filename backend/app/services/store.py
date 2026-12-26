from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Any

from app.schemas.form import CanonicalFormSchema

BACKEND_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = BACKEND_ROOT / "data"
UPLOADS_DIR = BACKEND_ROOT / "tmp" / "uploads"
DB_PATH = DATA_DIR / "formsathi.db"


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
