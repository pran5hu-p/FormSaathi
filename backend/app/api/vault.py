import base64

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app.services.store import (
    delete_vault_entry,
    get_signature_png,
    list_vault_entries,
    save_signature_png,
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


class VaultUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entries: list[VaultEntry] = Field(default_factory=list)


class SignatureUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data_url: str = Field(..., min_length=20)


class SignatureStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    has_signature: bool


@router.get("", response_model=VaultListResponse)
async def get_vault() -> VaultListResponse:
    """List saved Profile Vault entries and signature status."""
    raw = list_vault_entries()
    return VaultListResponse(
        entries=[VaultEntry(**item) for item in raw],
        has_signature=signature_exists(),
    )


@router.put("", response_model=VaultListResponse)
async def put_vault(payload: VaultUpsertRequest) -> VaultListResponse:
    """Upsert reusable Profile Vault entries."""
    updated = upsert_vault_entries([entry.model_dump() for entry in payload.entries])
    return VaultListResponse(
        entries=[VaultEntry(**item) for item in updated],
        has_signature=signature_exists(),
    )


@router.delete("/{key}", response_model=VaultListResponse)
async def remove_vault_entry(key: str) -> VaultListResponse:
    """Delete a single entry from the Profile Vault."""
    deleted = delete_vault_entry(key)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Vault entry '{key}' not found.")
    return VaultListResponse(
        entries=[VaultEntry(**item) for item in list_vault_entries()],
        has_signature=signature_exists(),
    )


@router.post("/signature", response_model=SignatureStatusResponse)
async def upload_signature(payload: SignatureUploadRequest) -> SignatureStatusResponse:
    """Save the user's drawn canvas signature as a transparent PNG."""
    raw_url = payload.data_url.strip()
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

    save_signature_png(png_bytes)
    return SignatureStatusResponse(has_signature=True)


@router.get("/signature")
async def get_signature() -> Response:
    """Fetch the user's saved transparent PNG signature."""
    png = get_signature_png()
    if png is None:
        raise HTTPException(status_code=404, detail="No signature saved yet.")
    return Response(content=png, media_type="image/png")
