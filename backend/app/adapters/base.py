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
        """Inspect an uploaded form and normalize it into CanonicalFormSchema.

        Args:
            file_bytes: Raw bytes of the uploaded form document (PDF or image).
            filename: Original uploaded filename.
            form_id: Optional caller-provided UUID for the form record.

        Returns:
            Adapter-agnostic `CanonicalFormSchema` with normalized `bbox` coords.
        """

    @abstractmethod
    async def fill(
        self,
        file_bytes: bytes,
        schema: CanonicalFormSchema,
    ) -> bytes:
        """Render the validated, HITL-approved schema back onto the form document.

        Args:
            file_bytes: Raw bytes of the original uploaded form document.
            schema: Validated, user-approved `CanonicalFormSchema`.

        Returns:
            Bytes of the filled PDF or annotated image ready for download.
        """
