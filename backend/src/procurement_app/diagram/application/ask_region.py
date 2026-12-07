"""Use case: answer a question about a selected page region with the vision model.

Rendering, words and the model are ports (`application/ports.py`); this class only
orders the steps, formats the authoritative text-layer context and records the KPI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from procurement_app.diagram.application.ports import (
    DocumentFileLocator,
    PageRenderer,
    VisionModel,
)
from procurement_app.diagram.application.prompts import format_region_context
from procurement_app.diagram.domain.models import RegionAnswer, RegionQuestion
from procurement_app.shared import kpis
from procurement_app.shared.kernel import BBox, DocumentNotFoundError
from procurement_app.shared.telemetry import NoopTelemetry, Telemetry, measured

DEFAULT_DPI = 220


@dataclass(frozen=True, slots=True)
class AskAboutRegion:
    """Raises `DocumentNotFoundError`, `DocumentNotReadyError` (from the locator),
    `PageOutOfRangeError` (from the renderer) and `VisionModelError` (from the model)."""

    files: DocumentFileLocator
    renderer: PageRenderer
    vision: VisionModel
    dpi: int = DEFAULT_DPI
    telemetry: Telemetry = field(default_factory=NoopTelemetry)

    def execute(self, question: RegionQuestion) -> RegionAnswer:
        with measured(self.telemetry, kpis.REGION_QUESTIONS):
            path = self.files.pdf_path(question.document_id)
            try:
                crop = self.renderer.render_region(path, question.page, question.bbox, self.dpi)
                words = self.renderer.words_in_region(path, question.page, question.bbox)
            except FileNotFoundError:  # the record exists but the stored PDF is gone
                raise DocumentNotFoundError(str(question.document_id)) from None
            context = format_region_context(words, question.page)
            text = self.vision.ask(crop, question.question.strip(), context)
        return RegionAnswer(text=text, crop_png=crop, region_text=words)

    def answer(self, document_id: UUID, page: int, bbox: BBox, question: str) -> str:
        """The `qa.RegionQuestionAnswerer` shape: the agent tool only needs the text."""
        return self.execute(RegionQuestion(document_id, page, bbox, question)).text
