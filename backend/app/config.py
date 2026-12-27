"""Centralized environment configuration for FormSathi backend.

Loads from `.env` (via `python-dotenv`) without ever hardcoding secrets.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parents[1]
APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
IS_PRODUCTION = APP_ENV == "production"

DATA_DIR = Path(os.getenv("DATA_DIR", str(BACKEND_ROOT / "data"))).resolve()
UPLOADS_DIR = DATA_DIR / "uploads"
TTS_CACHE_DIR = DATA_DIR / "tts_cache"
TTS_CACHE_MAX_FILES = 50
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "10"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024


def normalize_async_database_url(raw_url: str) -> tuple[str, dict]:
    """Normalize Postgres/Neon or SQLite URLs for SQLAlchemy 2.0 async engines.

    Returns `(sqlalchemy_url, connect_args)`.
    """
    url = raw_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    connect_args: dict = {}
    if url.startswith("postgresql+asyncpg://"):
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        sslmode = qs.pop("sslmode", [None])[0]
        # asyncpg does not accept libpq `channel_binding` or `sslmode` query params
        qs.pop("channel_binding", None)
        if sslmode and sslmode.lower() in {"require", "verify-ca", "verify-full"}:
            connect_args["ssl"] = "require"
        new_query = urlencode(qs, doseq=True)
        url = urlunparse(parsed._replace(query=new_query))
    return url, connect_args


def normalize_psycopg_checkpoint_url(raw_url: str) -> str:
    """Normalize a Postgres URL for `psycopg` / `AsyncPostgresSaver`."""
    url = raw_url.strip()
    if url.startswith("postgresql+asyncpg://"):
        url = "postgresql://" + url[len("postgresql+asyncpg://") :]
    elif url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def is_postgres_url(url: str) -> bool:
    lower = url.strip().lower()
    return lower.startswith(("postgres://", "postgresql://", "postgresql+asyncpg://"))


_DEFAULT_SQLITE_URL = f"sqlite+aiosqlite:///{(DATA_DIR / 'formsathi.db').as_posix()}"
_RAW_DATABASE_URL = os.getenv("DATABASE_URL", _DEFAULT_SQLITE_URL).strip()
if _RAW_DATABASE_URL.startswith("sqlite:///"):
    _RAW_DATABASE_URL = "sqlite+aiosqlite:///" + _RAW_DATABASE_URL[len("sqlite:///") :]

DATABASE_URL, DB_CONNECT_ARGS = normalize_async_database_url(_RAW_DATABASE_URL)

_RAW_CHECKPOINT_URL = os.getenv("CHECKPOINT_DB_URL", "").strip()
if _RAW_CHECKPOINT_URL:
    CHECKPOINT_DB_URL = _RAW_CHECKPOINT_URL
elif is_postgres_url(_RAW_DATABASE_URL):
    CHECKPOINT_DB_URL = normalize_psycopg_checkpoint_url(_RAW_DATABASE_URL)
else:
    CHECKPOINT_DB_URL = str((DATA_DIR / "langgraph_checkpoints.sqlite").resolve())

ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "ALLOWED_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000",
    ).split(",")
    if origin.strip()
]

_DEV_JWT_FALLBACK = "dev-only-insecure-formsathi-secret-change-in-production"
_ENV_JWT_SECRET = os.getenv("JWT_SECRET_KEY", "").strip()
if IS_PRODUCTION and not _ENV_JWT_SECRET:
    raise RuntimeError(
        "JWT_SECRET_KEY environment variable is required when APP_ENV=production."
    )
if not _ENV_JWT_SECRET:
    logger.warning(
        "JWT_SECRET_KEY is unset; using insecure dev fallback (APP_ENV=%s).", APP_ENV
    )
JWT_SECRET_KEY = _ENV_JWT_SECRET or _DEV_JWT_FALLBACK
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "10080"))  # 7 days

AUTH_COOKIE_NAME = "formsathi_access_token"
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "true" if IS_PRODUCTION else "false").lower() == "true"
COOKIE_SAMESITE = os.getenv("COOKIE_SAMESITE", "none" if IS_PRODUCTION else "lax").lower()
