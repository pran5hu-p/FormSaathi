"""SQLAlchemy 2.0 async engine, ORM models, and idempotent schema initialization.

Supports both local SQLite (`aiosqlite`) and Neon/PostgreSQL (`asyncpg`) with
identical models.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import DATA_DIR, DATABASE_URL, DB_CONNECT_ARGS, UPLOADS_DIR, is_postgres_url


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    signature_png: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    preferred_language: Mapped[str] = mapped_column(String(32), nullable=False, default="hinglish")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class VaultEntry(Base):
    __tablename__ = "vault_entries"
    __table_args__ = (UniqueConstraint("user_id", "key", name="uq_vault_user_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    label: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class FormRecord(Base):
    __tablename__ = "forms"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    source_type: Mapped[str] = mapped_column(String(64), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False, default="")
    file_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    schema_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="in_review")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ExplanationCache(Base):
    """Globally shared cache of non-personal bureaucratic field explanations."""

    __tablename__ = "explanation_cache"

    cache_key: Mapped[str] = mapped_column(String(512), primary_key=True)
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    language: Mapped[str] = mapped_column(String(32), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class UserSignature(Base):
    """Per-user named signatures (supports multiple signers + one default)."""

    __tablename__ = "signatures"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    image_png: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


_engine_kwargs: dict = {"pool_pre_ping": True}
if is_postgres_url(DATABASE_URL):
    _engine_kwargs["pool_recycle"] = 240
else:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
if DB_CONNECT_ARGS:
    _engine_kwargs["connect_args"] = DB_CONNECT_ARGS

engine: AsyncEngine = create_async_engine(DATABASE_URL, **_engine_kwargs)
async_session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def init_db() -> None:
    """Create missing tables idempotently on startup (never drops existing data).

    On local SQLite, if pre-auth legacy `vault_entries` or `forms` tables exist
    without a `user_id` column, rename them to `*_legacy` so `create_all` can
    create the new per-user isolated schema without data loss.
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    async with engine.begin() as conn:
        if not is_postgres_url(DATABASE_URL):
            def _migrate_legacy_sqlite(sync_conn) -> None:
                for tbl in ("vault_entries", "forms"):
                    cols = [
                        row[1]
                        for row in sync_conn.exec_driver_sql(f"PRAGMA table_info({tbl})").fetchall()
                    ]
                    if cols and "user_id" not in cols:
                        legacy = f"{tbl}_legacy"
                        legacy_exists = sync_conn.exec_driver_sql(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                            (legacy,),
                        ).fetchone()
                        if not legacy_exists:
                            sync_conn.exec_driver_sql(f"ALTER TABLE {tbl} RENAME TO {legacy}")

            await conn.run_sync(_migrate_legacy_sqlite)
        await conn.run_sync(Base.metadata.create_all)
        # Ensure existing pre-History `forms` tables receive nullable `file_bytes`
        if not is_postgres_url(DATABASE_URL):
            def _ensure_sqlite_file_bytes(sync_conn) -> None:
                cols = [
                    row[1]
                    for row in sync_conn.exec_driver_sql("PRAGMA table_info(forms)").fetchall()
                ]
                if cols and "file_bytes" not in cols:
                    sync_conn.exec_driver_sql("ALTER TABLE forms ADD COLUMN file_bytes BLOB")

            await conn.run_sync(_ensure_sqlite_file_bytes)
        else:
            await conn.exec_driver_sql(
                "ALTER TABLE forms ADD COLUMN IF NOT EXISTS file_bytes BYTEA"
            )


async def close_db() -> None:
    """Dispose the async SQLAlchemy engine cleanly on shutdown."""
    await engine.dispose()


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_factory() as session:
        yield session
