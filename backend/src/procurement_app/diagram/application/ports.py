"""Diagram ports. `DocumentFileLocator` is satisfied by Library's `DocumentFiles`."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol
from uuid import UUID

from procurement_app.shared.kernel import BBox


class DocumentFileLocator(Protocol):
    def pdf_path(self, document_id: UUID) -> Path: ...


class PageRenderer(Protocol):
    def render_region(self, pdf_path: Path, page: int, bbox: BBox, dpi: int) -> bytes:
        """PNG bytes of the region, rendered from the original PDF."""
        ...

    def words_in_region(self, pdf_path: Path, page: int, bbox: BBox) -> str: ...


class VisionModel(Protocol):
    def ask(self, image_png: bytes, question: str, context: str) -> str:
        """Answer `question` about the image. Raises `VisionModelError` on provider failure."""
        ...


class VisionModelError(RuntimeError):
    """The vision provider failed or returned nothing usable. Adapters raise it with a
    message that is safe to log: no API key, no image data, no SDK message."""
