"""Async SQLAlchemy 2.0 data-access layer + disk TTS cache helpers.

All user-owned data (`forms`, `vault_entries`, `users.signature_png`,
`users.preferred_language`) is strictly scoped by `user_id`.
Only `explanation_cache` (DB) and `tts_cache/` (disk, 50-file cap) are shared
globally because they contain zero personal data.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import defer

from app.config import (
    DATA_DIR,
    TTS_CACHE_DIR,
    TTS_CACHE_MAX_FILES,
    UPLOADS_DIR,
)
from app.schemas.form import CanonicalFormSchema
from app.services.db import (
    ExplanationCache,
    FormRecord,
    User,
    UserSignature,
    VaultEntry,
    async_session_factory,
)


def _ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)


# --- Forms (scoped by user_id) ---


async def save_form_record(
    *,
    user_id: str,
    form_id: str,
    filename: str,
    content_type: str,
    file_bytes: bytes,
    schema: CanonicalFormSchema,
    status: str = "in_review",
) -> None:
    """Persist an uploaded form's raw bytes and schema directly in the DB (Neon/SQLite)."""
    async with async_session_factory() as session:
        existing = (
            await session.execute(select(FormRecord).where(FormRecord.id == form_id))
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                FormRecord(
                    id=form_id,
                    user_id=user_id,
                    original_filename=filename,
                    content_type=content_type,
                    source_type=schema.source_type,
                    file_path="",
                    file_bytes=file_bytes,
                    schema_json=schema.model_dump_json(),
                    status=status,
                )
            )
        else:
            existing.original_filename = filename
            existing.content_type = content_type
            existing.source_type = schema.source_type
            existing.file_bytes = file_bytes
            existing.schema_json = schema.model_dump_json()
            existing.status = status
        await session.commit()


async def get_form_record(form_id: str, include_bytes: bool = True) -> dict[str, Any] | None:
    """Return a form record dict by ID (caller must verify `record['user_id']`)."""
    stmt = select(FormRecord).where(FormRecord.id == form_id)
    if not include_bytes:
        stmt = stmt.options(defer(FormRecord.file_bytes))
    async with async_session_factory() as session:
        row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        return None
    raw_bytes: bytes | None = None
    if include_bytes:
        raw_bytes = bytes(row.file_bytes) if row.file_bytes is not None else None
        if raw_bytes is None and row.file_path:
            legacy_path = Path(row.file_path)
            if legacy_path.exists():
                raw_bytes = legacy_path.read_bytes()
    return {
        "form_id": row.id,
        "user_id": row.user_id,
        "filename": row.original_filename,
        "content_type": row.content_type,
        "source_type": row.source_type,
        "file_path": row.file_path,
        "file_bytes": raw_bytes,
        "schema_json": row.schema_json,
        "status": row.status,
        "created_at": row.created_at.isoformat(),
    }


async def list_user_forms(user_id: str) -> list[dict[str, Any]]:
    """List a user's forms (newest first) without loading binary `file_bytes` into RAM."""
    async with async_session_factory() as session:
        rows = (
            await session.execute(
                select(FormRecord)
                .options(defer(FormRecord.file_bytes))
                .where(FormRecord.user_id == user_id)
                .order_by(FormRecord.created_at.desc())
            )
        ).scalars().all()

    summaries: list[dict[str, Any]] = []
    for row in rows:
        try:
            parsed = CanonicalFormSchema.model_validate_json(row.schema_json)
            title = parsed.title
            total = len(parsed.fields)
            filled = sum(
                1
                for f in parsed.fields
                if (f.value is True if f.type.value == "checkbox" else f.value is not None and str(f.value).strip() != "")
            )
        except Exception:
            title = row.original_filename
            total = 0
            filled = 0
        summaries.append(
            {
                "form_id": row.id,
                "title": title,
                "original_filename": row.original_filename,
                "source_type": row.source_type,
                "status": row.status,
                "filled_count": filled,
                "total_count": total,
                "created_at": row.created_at.isoformat(),
            }
        )
    return summaries


async def delete_form_record(user_id: str, form_id: str) -> bool:
    """Delete a single form row owned by `user_id` (and any legacy disk file)."""
    async with async_session_factory() as session:
        row = (
            await session.execute(
                select(FormRecord)
                .options(defer(FormRecord.file_bytes))
                .where(FormRecord.id == form_id, FormRecord.user_id == user_id)
            )
        ).scalar_one_or_none()
        if row is None:
            return False
        legacy_path = Path(row.file_path) if row.file_path else None
        await session.delete(row)
        await session.commit()

    if legacy_path and legacy_path.exists():
        try:
            legacy_path.unlink()
        except OSError:
            pass
    return True


async def update_form_schema(
    user_id: str,
    form_id: str,
    schema: CanonicalFormSchema,
    status: str | None = None,
) -> None:
    """Update serialized `CanonicalFormSchema` for a form owned by `user_id`."""
    async with async_session_factory() as session:
        row = (
            await session.execute(
                select(FormRecord).where(
                    FormRecord.id == form_id,
                    FormRecord.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return
        row.schema_json = schema.model_dump_json()
        if status is not None:
            row.status = status
        await session.commit()


# --- Profile Vault (scoped by user_id) ---


async def list_vault_entries(user_id: str) -> list[dict[str, str]]:
    """Return all Vault entries owned by `user_id`, sorted by label."""
    async with async_session_factory() as session:
        rows = (
            await session.execute(
                select(VaultEntry)
                .where(VaultEntry.user_id == user_id)
                .order_by(VaultEntry.label.asc())
            )
        ).scalars().all()
    return [
        {
            "key": r.key,
            "label": r.label,
            "value": r.value,
            "updated_at": r.updated_at.isoformat(),
        }
        for r in rows
    ]


async def get_vault_map(user_id: str) -> dict[str, str]:
    return {entry["key"]: entry["value"] for entry in await list_vault_entries(user_id)}


async def upsert_vault_entries(
    user_id: str,
    entries: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Insert or update reusable Profile Vault entries scoped to `user_id`."""
    now = datetime.now(timezone.utc)
    async with async_session_factory() as session:
        for entry in entries:
            key = entry["key"].strip().lower().replace(" ", "_")
            if not key:
                continue
            label = entry.get("label", "").strip() or key.replace("_", " ").title()
            value = entry.get("value", "").strip()

            existing = (
                await session.execute(
                    select(VaultEntry).where(
                        VaultEntry.user_id == user_id,
                        VaultEntry.key == key,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    VaultEntry(
                        user_id=user_id,
                        key=key,
                        label=label,
                        value=value,
                        updated_at=now,
                    )
                )
            else:
                existing.label = label
                existing.value = value
                existing.updated_at = now
        await session.commit()
    return await list_vault_entries(user_id)


async def delete_vault_entry(user_id: str, key: str) -> bool:
    """Delete a Vault entry scoped to `user_id`."""
    async with async_session_factory() as session:
        result = await session.execute(
            delete(VaultEntry).where(
                VaultEntry.user_id == user_id,
                VaultEntry.key == key,
            )
        )
        await session.commit()
    return (result.rowcount or 0) > 0


# --- User Settings (scoped by user_id) ---


async def get_preferred_language(user_id: str) -> str:
    """Return the user's saved preferred language code (defaults to 'hinglish')."""
    async with async_session_factory() as session:
        user = (
            await session.execute(select(User).where(User.id == user_id))
        ).scalar_one_or_none()
    return user.preferred_language if user and user.preferred_language else "hinglish"


async def set_preferred_language(user_id: str, language_code: str) -> str:
    """Persist the user's preferred explanation/reply language on `users`."""
    cleaned = language_code.strip() or "hinglish"
    async with async_session_factory() as session:
        user = (
            await session.execute(select(User).where(User.id == user_id))
        ).scalar_one_or_none()
        if user is not None:
            user.preferred_language = cleaned
            await session.commit()
    return cleaned


# --- Multi-Signature (stored in `signatures` table, scoped by user_id) ---


async def _migrate_legacy_user_signature(session: Any, user_id: str) -> None:
    """Promote a legacy `users.signature_png` into `signatures` once if none exist."""
    existing = (
        await session.execute(
            select(UserSignature.id).where(UserSignature.user_id == user_id).limit(1)
        )
    ).first()
    if existing is not None:
        return
    user = (
        await session.execute(select(User).where(User.id == user_id))
    ).scalar_one_or_none()
    if user is not None and user.signature_png:
        session.add(
            UserSignature(
                user_id=user_id,
                label="My Signature",
                image_png=bytes(user.signature_png),
                is_default=True,
            )
        )
        await session.commit()


async def list_user_signatures(user_id: str) -> list[dict[str, Any]]:
    """Return metadata for all signatures owned by `user_id` (default first)."""
    async with async_session_factory() as session:
        await _migrate_legacy_user_signature(session, user_id)
        rows = (
            await session.execute(
                select(UserSignature)
                .where(UserSignature.user_id == user_id)
                .order_by(UserSignature.is_default.desc(), UserSignature.created_at.desc())
            )
        ).scalars().all()
    return [
        {
            "id": r.id,
            "label": r.label,
            "is_default": r.is_default,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


async def get_user_signature_png(
    user_id: str,
    signature_id: str | None = None,
) -> tuple[str, bytes] | None:
    """Return `(sig_id, png_bytes)` for a specific owned signature or the user's default."""
    async with async_session_factory() as session:
        await _migrate_legacy_user_signature(session, user_id)
        if signature_id:
            row = (
                await session.execute(
                    select(UserSignature).where(
                        UserSignature.id == signature_id,
                        UserSignature.user_id == user_id,
                    )
                )
            ).scalar_one_or_none()
        else:
            row = (
                await session.execute(
                    select(UserSignature)
                    .where(UserSignature.user_id == user_id)
                    .order_by(UserSignature.is_default.desc(), UserSignature.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
    if row is None or not row.image_png:
        return None
    return row.id, bytes(row.image_png)


async def save_user_signature(
    user_id: str,
    label: str,
    png_bytes: bytes,
    is_default: bool = False,
) -> dict[str, Any]:
    """Create a new named signature for `user_id` (first saved automatically becomes default)."""
    clean_label = label.strip() or "My Signature"
    async with async_session_factory() as session:
        await _migrate_legacy_user_signature(session, user_id)
        has_any = (
            await session.execute(
                select(UserSignature.id).where(UserSignature.user_id == user_id).limit(1)
            )
        ).first() is not None
        make_default = is_default or not has_any

        if make_default:
            existing_rows = (
                await session.execute(
                    select(UserSignature).where(UserSignature.user_id == user_id)
                )
            ).scalars().all()
            for row in existing_rows:
                row.is_default = False

        sig = UserSignature(
            user_id=user_id,
            label=clean_label,
            image_png=png_bytes,
            is_default=make_default,
        )
        session.add(sig)

        if make_default:
            user = (
                await session.execute(select(User).where(User.id == user_id))
            ).scalar_one_or_none()
            if user is not None:
                user.signature_png = png_bytes

        await session.commit()
        await session.refresh(sig)
    return {
        "id": sig.id,
        "label": sig.label,
        "is_default": sig.is_default,
        "created_at": sig.created_at.isoformat(),
    }


async def set_default_signature(user_id: str, signature_id: str) -> bool:
    """Mark `signature_id` as the default signature for `user_id`."""
    async with async_session_factory() as session:
        await _migrate_legacy_user_signature(session, user_id)
        rows = (
            await session.execute(
                select(UserSignature).where(UserSignature.user_id == user_id)
            )
        ).scalars().all()
        target = next((r for r in rows if r.id == signature_id), None)
        if target is None:
            return False
        for r in rows:
            r.is_default = r.id == signature_id
        user = (
            await session.execute(select(User).where(User.id == user_id))
        ).scalar_one_or_none()
        if user is not None:
            user.signature_png = bytes(target.image_png)
        await session.commit()
    return True


async def delete_user_signature(user_id: str, signature_id: str) -> bool:
    """Delete one owned signature and promote the next most recent if it was default."""
    async with async_session_factory() as session:
        await _migrate_legacy_user_signature(session, user_id)
        target = (
            await session.execute(
                select(UserSignature).where(
                    UserSignature.id == signature_id,
                    UserSignature.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if target is None:
            return False
        was_default = target.is_default
        await session.delete(target)
        await session.flush()

        user = (
            await session.execute(select(User).where(User.id == user_id))
        ).scalar_one_or_none()
        if was_default:
            replacement = (
                await session.execute(
                    select(UserSignature)
                    .where(UserSignature.user_id == user_id)
                    .order_by(UserSignature.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if replacement is not None:
                replacement.is_default = True
                if user is not None:
                    user.signature_png = bytes(replacement.image_png)
            elif user is not None:
                user.signature_png = None
        await session.commit()
    return True


# Backward-compatible single-signature wrappers


async def signature_exists(user_id: str) -> bool:
    return (await get_signature_png(user_id)) is not None


async def save_signature_png(user_id: str, png_bytes: bytes) -> None:
    await save_user_signature(user_id, label="My Signature", png_bytes=png_bytes, is_default=True)


async def get_signature_png(user_id: str) -> bytes | None:
    found = await get_user_signature_png(user_id)
    return found[1] if found else None


async def delete_signature_png(user_id: str) -> bool:
    async with async_session_factory() as session:
        await session.execute(delete(UserSignature).where(UserSignature.user_id == user_id))
        user = (
            await session.execute(select(User).where(User.id == user_id))
        ).scalar_one_or_none()
        if user is None:
            return False
        user.signature_png = None
        await session.commit()
    return True


# --- Explanation Cache (globally shared, zero personal data) ---


def _explanation_cache_key(label: str, language: str) -> str:
    return f"{label.strip().lower()}::{language.strip().lower()}"


async def get_cached_explanation(label: str, language: str) -> str | None:
    """Return a cached explanation for `(label, language)`, or None."""
    key = _explanation_cache_key(label, language)
    async with async_session_factory() as session:
        row = (
            await session.execute(
                select(ExplanationCache).where(ExplanationCache.cache_key == key)
            )
        ).scalar_one_or_none()
    return row.explanation if row else None


async def save_cached_explanation(label: str, language: str, explanation: str) -> None:
    """Persist a non-fallback field explanation in the global `explanation_cache`."""
    cleaned = explanation.strip()
    if not cleaned:
        return
    key = _explanation_cache_key(label, language)
    now = datetime.now(timezone.utc)
    async with async_session_factory() as session:
        existing = (
            await session.execute(
                select(ExplanationCache).where(ExplanationCache.cache_key == key)
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                ExplanationCache(
                    cache_key=key,
                    label=label.strip(),
                    language=language.strip(),
                    explanation=cleaned,
                    created_at=now,
                )
            )
        else:
            existing.explanation = cleaned
            existing.created_at = now
        await session.commit()


# --- TTS Audio Cache (globally shared on disk, 50-file cap) ---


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
