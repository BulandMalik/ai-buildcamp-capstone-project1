"""Library domain: the Document aggregate and the parse/chunk models it owns."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from procurement_app.shared.kernel import ContentSource, Provenance
from procurement_app.shared.telemetry import is_valid_app_tid


class DocumentStatus(StrEnum):
    QUEUED = "queued"
    PARSING = "parsing"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


class IllegalTransitionError(Exception):
    """Raised when a Document is asked to move to a status its lifecycle forbids."""


# Lifecycle: queued -> parsing -> indexing -> ready; any active state -> failed;
# failed or ready -> queued (retry / re-index).
_ALLOWED: dict[DocumentStatus, frozenset[DocumentStatus]] = {
    DocumentStatus.QUEUED: frozenset({DocumentStatus.PARSING, DocumentStatus.FAILED}),
    DocumentStatus.PARSING: frozenset({DocumentStatus.INDEXING, DocumentStatus.FAILED}),
    DocumentStatus.INDEXING: frozenset({DocumentStatus.READY, DocumentStatus.FAILED}),
    DocumentStatus.READY: frozenset({DocumentStatus.QUEUED}),
    DocumentStatus.FAILED: frozenset({DocumentStatus.QUEUED}),
}


@dataclass(frozen=True, slots=True)
class Document:
    """Aggregate root of the Library context.

    Immutable: every transition returns a new Document, so a repository saves a
    complete, valid state or nothing. Status changes go through the methods below,
    never through `dataclasses.replace` from outside this module.
    """

    id: UUID
    filename: str
    sha256: str
    status: DocumentStatus
    created_at: datetime
    page_count: int | None = None
    error: str | None = None
    created_app_tid: str | None = None  # the upload's application transaction id

    @classmethod
    def register(
        cls,
        document_id: UUID,
        filename: str,
        sha256: str,
        now: datetime,
        *,
        created_app_tid: str | None = None,
        page_count: int | None = None,
    ) -> Document:
        if not filename.strip():
            raise ValueError("filename must not be empty")
        if len(sha256) != 64:
            raise ValueError("sha256 must be a 64-character hex digest")
        if created_app_tid is not None and not is_valid_app_tid(created_app_tid):
            raise ValueError("created_app_tid must be 32 lowercase hex characters")
        if page_count is not None and page_count < 1:
            raise ValueError("page_count must be >= 1")
        return cls(
            document_id,
            filename,
            sha256,
            DocumentStatus.QUEUED,
            now,
            page_count=page_count,
            created_app_tid=created_app_tid,
        )

    def _to(self, status: DocumentStatus, **changes: object) -> Document:
        if status not in _ALLOWED[self.status]:
            raise IllegalTransitionError(f"{self.status} -> {status} is not allowed")
        return replace(self, status=status, **changes)  # type: ignore[arg-type]

    def start_parsing(self) -> Document:
        return self._to(DocumentStatus.PARSING, error=None)

    def start_indexing(self, page_count: int) -> Document:
        if page_count < 1:
            raise ValueError("page_count must be >= 1")
        return self._to(DocumentStatus.INDEXING, page_count=page_count)

    def mark_ready(self) -> Document:
        return self._to(DocumentStatus.READY)

    def mark_failed(self, error: str) -> Document:
        if not error.strip():
            raise ValueError("a failed document needs an error message")
        return self._to(DocumentStatus.FAILED, error=error)

    def requeue(self) -> Document:
        return self._to(DocumentStatus.QUEUED, error=None)

    @property
    def is_searchable(self) -> bool:
        return self.status is DocumentStatus.READY


class ElementKind(StrEnum):
    HEADING = "heading"
    TEXT = "text"
    LIST_ITEM = "list_item"
    TABLE = "table"
    FIGURE = "figure"
    CAPTION = "caption"
    FORMULA = "formula"
    PAGE_FURNITURE = "page_furniture"  # headers/footers; dropped before chunking


@dataclass(frozen=True, slots=True)
class Element:
    """One layout element produced by a parser. Tables carry markdown in `text`."""

    kind: ElementKind
    text: str
    provenance: tuple[Provenance, ...]
    section_path: tuple[str, ...] = ()
    label: str | None = None  # e.g. "Table 2", "Figure 7"
    source: ContentSource = ContentSource.TEXT_LAYER


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    page_count: int
    elements: tuple[Element, ...]
    pages_without_text_layer: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class Chunk:
    """Unit of indexing (internal to Library). `embed_text` adds a context header."""

    id: UUID
    document_id: UUID
    ordinal: int
    kind: ElementKind
    text: str
    embed_text: str
    provenance: tuple[Provenance, ...]
    section_path: tuple[str, ...] = ()
    source: ContentSource = ContentSource.TEXT_LAYER


@dataclass(frozen=True, slots=True)
class FigureDescription:
    """What the vision model extracted from one figure, picture, diagram or table image.

    Indexed as its own chunk (source=VISION_MODEL) next to the figure's caption, so
    questions about plots, pinouts or drawings can be retrieved and cited.
    """

    summary: str  # what the figure shows, in one or two sentences
    transcribed_text: str  # every label, axis title, unit and legend entry visible
    data_markdown: str | None = None  # tables/series read from the image; approximate

    def to_text(self, label: str | None) -> str:
        parts = [f"{label}: {self.summary}" if label else self.summary]
        if self.transcribed_text.strip():
            parts.append(f"Text in figure: {self.transcribed_text.strip()}")
        if self.data_markdown and self.data_markdown.strip():
            parts.append(f"Values read from figure (approximate):\n{self.data_markdown.strip()}")
        return "\n".join(parts)
