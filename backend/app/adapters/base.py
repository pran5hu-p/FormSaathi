from abc import ABC, abstractmethod
from pathlib import Path

from app.schemas.form import CanonicalFormSchema


class FormAdapter(ABC):
    """Contract for all Phase 1 (and future Phase 2) form adapters."""

    @abstractmethod
    async def extract(self, file_path: Path, form_id: str) -> CanonicalFormSchema:
        """Inspect an uploaded form and normalize it into CanonicalFormSchema."""

    @abstractmethod
    async def fill(
        self,
        source_path: Path,
        schema: CanonicalFormSchema,
        output_path: Path,
    ) -> Path:
        """Render the validated, HITL-approved schema back onto the form document."""
