"""Shared kernel: page geometry, the Passage exchanged between contexts, and the error
types that cross a context boundary (Library raises them, Diagram and the HTTP layers map them)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class ContentSource(StrEnum):
    """How a piece of text was obtained. Drives how much the answer may trust it."""

    TEXT_LAYER = "text_layer"  # exact text from the PDF
    OCR = "ocr"  # read from pixels by an OCR engine
    VISION_MODEL = "vision_model"  # described/read by a vision LLM: treat numbers as approximate


class InvalidBBoxError(ValueError):
    """Raised when a bounding box is outside [0, 1] or has no area."""


class DocumentNotFoundError(LookupError):
    """No document with this id (also raised for a document deleted meanwhile)."""


class DocumentNotReadyError(RuntimeError):
    """The document exists but is not searchable yet (still processing, or failed)."""


class PageOutOfRangeError(ValueError):
    """The requested page is not within 1..page_count of the PDF."""


@dataclass(frozen=True, slots=True)
class BBox:
    """Box on a page, normalized to [0, 1] with a top-left origin.

    Adapters convert from their native coordinates (e.g. PDF points with a
    bottom-left origin) exactly once, at ingestion, so the UI can draw it directly.
    """

    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self) -> None:
        coords = (self.x0, self.y0, self.x1, self.y1)
        if any(not 0.0 <= c <= 1.0 for c in coords):
            raise InvalidBBoxError(f"coordinates must be within [0, 1]: {coords}")
        if self.x0 >= self.x1 or self.y0 >= self.y1:
            raise InvalidBBoxError(f"box must have positive area: {coords}")

    @property
    def area(self) -> float:
        return (self.x1 - self.x0) * (self.y1 - self.y0)


@dataclass(frozen=True, slots=True)
class Provenance:
    """Where a piece of content sits in the source PDF. `page` is 1-based."""

    page: int
    bbox: BBox

    def __post_init__(self) -> None:
        if self.page < 1:
            raise ValueError(f"page must be >= 1, got {self.page}")


@dataclass(frozen=True, slots=True)
class Passage:
    """A retrieved piece of a datasheet: the published language from Library to Q&A.

    Library's internal `Chunk` (ordinal, embed text, ...) never leaves Library;
    other contexts only ever see Passages.
    """

    document_id: UUID
    text: str
    provenance: tuple[Provenance, ...]
    section_path: tuple[str, ...]
    score: float
    source: ContentSource = ContentSource.TEXT_LAYER

    @property
    def is_approximate(self) -> bool:
        return self.source is ContentSource.VISION_MODEL
