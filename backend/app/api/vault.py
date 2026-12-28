"""User-scoped Profile Vault & Multi-Signature routes (all protected by JWT/cookie auth)."""

from __future__ import annotations

import base64

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app.services.auth import get_current_user
from app.services.db import User
from app.services.store import (
    delete_signature_png,
    delete_user_signature,
    delete_vault_entry,
    get_preferred_language,
    get_signature_png,
    get_user_signature_png,
    list_user_signatures,
    list_vault_entries,
    save_signature_png,
    save_user_signature,
    set_default_signature,
    set_preferred_language,
    signature_exists,
    upsert_vault_entries,
)

router = APIRouter(prefix="/api/vault", tags=["vault"])


class VaultEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(..., min_length=1)
    label: str = ""
    value: str = ""
    updated_at: str | None = None


class VaultListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entries: list[VaultEntry]
    has_signature: bool
    preferred_language: str = "hinglish"


class VaultUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entries: list[VaultEntry] = Field(default_factory=list)
    preferred_language: str | None = None


class SignatureUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data_url: str = Field(..., min_length=20)
    label: str = Field(default="My Signature", max_length=120)
    is_default: bool = False


class SignatureMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    is_default: bool
    created_at: str


class SignatureListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    signatures: list[SignatureMeta]


class SignatureStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    has_signature: bool


def _decode_png_data_url(data_url: str) -> bytes:
    raw_url = data_url.strip()
    if "," in raw_url and raw_url.startswith("data:image/"):
        _, b64 = raw_url.split(",", 1)
    else:
        b64 = raw_url
    try:
        png_bytes = base64.b64decode(b64)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid base64 signature data.") from exc
    if not png_bytes.startswith(b"\x89PNG"):
        raise HTTPException(status_code=400, detail="Signature must be a PNG image.")
    return png_bytes


@router.get("", response_model=VaultListResponse)
async def get_vault(current_user: User = Depends(get_current_user)) -> VaultListResponse:
    """List saved Profile Vault entries, preferred language, and signature status."""
    raw = await list_vault_entries(current_user.id)
    return VaultListResponse(
        entries=[VaultEntry(**item) for item in raw],
        has_signature=await signature_exists(current_user.id),
        preferred_language=await get_preferred_language(current_user.id),
    )


@router.put("", response_model=VaultListResponse)
async def put_vault(
    payload: VaultUpsertRequest,
    current_user: User = Depends(get_current_user),
) -> VaultListResponse:
    """Upsert reusable Profile Vault entries and optionally update preferred language."""
    if payload.preferred_language is not None:
        await set_preferred_language(current_user.id, payload.preferred_language)
    updated = (
        await upsert_vault_entries(
            current_user.id, [entry.model_dump() for entry in payload.entries]
        )
        if payload.entries
        else await list_vault_entries(current_user.id)
    )
    return VaultListResponse(
        entries=[VaultEntry(**item) for item in updated],
        has_signature=await signature_exists(current_user.id),
        preferred_language=await get_preferred_language(current_user.id),
    )


@router.delete("/{key}", response_model=VaultListResponse)
async def remove_vault_entry(
    key: str,
    current_user: User = Depends(get_current_user),
) -> VaultListResponse:
    """Delete a single entry from the logged-in user's Profile Vault."""
    deleted = await delete_vault_entry(current_user.id, key)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Vault entry '{key}' not found.")
    return VaultListResponse(
        entries=[VaultEntry(**item) for item in await list_vault_entries(current_user.id)],
        has_signature=await signature_exists(current_user.id),
        preferred_language=await get_preferred_language(current_user.id),
    )


# --- Multi-Signature Endpoints ---


@router.get("/signatures", response_model=SignatureListResponse)
async def get_signatures(
    current_user: User = Depends(get_current_user),
) -> SignatureListResponse:
    """List all named signatures saved by the logged-in user."""
    items = await list_user_signatures(current_user.id)
    return SignatureListResponse(signatures=[SignatureMeta(**item) for item in items])


@router.post("/signatures", response_model=SignatureMeta, status_code=201)
async def create_signature(
    payload: SignatureUploadRequest,
    current_user: User = Depends(get_current_user),
) -> SignatureMeta:
    """Save a new named signature for the logged-in user."""
    png_bytes = _decode_png_data_url(payload.data_url)
    created = await save_user_signature(
        user_id=current_user.id,
        label=payload.label,
        png_bytes=png_bytes,
        is_default=payload.is_default,
    )
    return SignatureMeta(**created)


@router.get("/signatures/{sig_id}")
async def get_signature_by_id(
    sig_id: str,
    current_user: User = Depends(get_current_user),
) -> Response:
    """Fetch a specific owned signature's PNG bytes."""
    found = await get_user_signature_png(current_user.id, signature_id=sig_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Signature not found.")
    return Response(content=found[1], media_type="image/png")


@router.patch("/signatures/{sig_id}/default", response_model=SignatureListResponse)
async def make_signature_default(
    sig_id: str,
    current_user: User = Depends(get_current_user),
) -> SignatureListResponse:
    """Mark one of the user's saved signatures as default."""
    ok = await set_default_signature(current_user.id, sig_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Signature not found.")
    items = await list_user_signatures(current_user.id)
    return SignatureListResponse(signatures=[SignatureMeta(**item) for item in items])


@router.delete("/signatures/{sig_id}", response_model=SignatureListResponse)
async def remove_signature_by_id(
    sig_id: str,
    current_user: User = Depends(get_current_user),
) -> SignatureListResponse:
    """Delete one saved signature owned by the logged-in user."""
    ok = await delete_user_signature(current_user.id, sig_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Signature not found.")
    items = await list_user_signatures(current_user.id)
    return SignatureListResponse(signatures=[SignatureMeta(**item) for item in items])


# --- Legacy Single-Signature Endpoints (operate on default signature) ---


@router.post("/signature", response_model=SignatureStatusResponse)
async def upload_signature(
    payload: SignatureUploadRequest,
    current_user: User = Depends(get_current_user),
) -> SignatureStatusResponse:
    """Save a default PNG signature (backward-compatible endpoint)."""
    png_bytes = _decode_png_data_url(payload.data_url)
    await save_signature_png(current_user.id, png_bytes)
    return SignatureStatusResponse(has_signature=True)


@router.get("/signature")
async def get_signature(current_user: User = Depends(get_current_user)) -> Response:
    """Fetch the logged-in user's default transparent PNG signature."""
    png = await get_signature_png(current_user.id)
    if png is None:
        raise HTTPException(status_code=404, detail="No signature saved yet.")
    return Response(content=png, media_type="image/png")


@router.delete("/signature", response_model=SignatureStatusResponse)
async def remove_signature(
    current_user: User = Depends(get_current_user),
) -> SignatureStatusResponse:
    """Delete all saved signatures for the logged-in user."""
    await delete_signature_png(current_user.id)
    return SignatureStatusResponse(has_signature=False)
