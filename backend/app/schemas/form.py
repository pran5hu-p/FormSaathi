from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class FieldType(str, Enum):
    TEXT = "text"
    DATE = "date"
    NUMBER = "number"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    SIGNATURE = "signature"


class FieldSource(str, Enum):
    VAULT = "vault"
    VOICE = "voice"
    MANUAL = "manual"
    MISSING = "missing"


class BoundingBox(BaseModel):
    """Normalized [x1, y1, x2, y2] coordinates in 0..1 space for a 1-indexed page."""

    model_config = ConfigDict(extra="forbid")

    x1: float = Field(..., ge=0.0, le=1.0)
    y1: float = Field(..., ge=0.0, le=1.0)
    x2: float = Field(..., ge=0.0, le=1.0)
    y2: float = Field(..., ge=0.0, le=1.0)
    page: int = Field(default=1, ge=1)


class FormField(BaseModel):
    """Single normalized field inside a CanonicalFormSchema."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    type: FieldType
    options: list[str] = Field(default_factory=list)
    required: bool = False
    target_ref: str = Field(..., min_length=1)
    bbox: BoundingBox | None = None
    value: str | bool | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    source: FieldSource = FieldSource.MISSING
    source_snippet: str | None = None
    is_reusable: bool = False
    explanation: str | None = None


class CanonicalFormSchema(BaseModel):
    """Adapter-agnostic representation consumed by LangGraph and the HITL UI."""

    model_config = ConfigDict(extra="forbid")

    form_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    source_type: Literal["acroform", "scanned_pdf", "image"]
    original_filename: str = Field(..., min_length=1)
    page_count: int = Field(default=1, ge=1)
    spoken_language: str | None = None
    fields: list[FormField] = Field(default_factory=list)
