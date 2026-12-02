"""Diagram domain: a question about a selected region of one page."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from procurement_app.shared.kernel import BBox

MIN_REGION_AREA = 0.0005  # about 1% x 5% of a page; smaller selections are accidental clicks
MAX_QUESTION_CHARS = 2000


@dataclass(frozen=True, slots=True)
class RegionQuestion:
    document_id: UUID
    page: int
    bbox: BBox
    question: str

    def __post_init__(self) -> None:
        if self.page < 1:
            raise ValueError("page must be >= 1")
        if self.bbox.area < MIN_REGION_AREA:
            raise ValueError("selected region is too small")
        if not self.question.strip() or len(self.question) > MAX_QUESTION_CHARS:
            raise ValueError(f"question must be 1 to {MAX_QUESTION_CHARS} characters")


@dataclass(frozen=True, slots=True)
class RegionAnswer:
    text: str
    crop_png: bytes  # exactly what the vision model saw; shown to the user
    region_text: str  # text-layer words found inside the region
