from abc import ABC, abstractmethod

from app.schemas.form import CanonicalFormSchema


class FormAdapter(ABC):
    """Contract for all Phase 1 (and future Phase 2) form adapters."""

    @abstractmethod
    async def extract(
        self,
        file_bytes: bytes,
        filename: str,
        form_id: str | None = None,
    ) -> CanonicalFormSchema:
        """Inspect an uploaded form and normalize it into CanonicalFormSchema."""

    @abstractmethod
    async def fill(
        self,
        file_bytes: bytes,
        schema: CanonicalFormSchema,
    ) -> bytes:
        """Render the validated, HITL-approved schema back onto the form document."""
