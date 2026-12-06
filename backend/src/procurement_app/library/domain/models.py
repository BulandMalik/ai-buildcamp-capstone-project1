"""Library domain: the Document aggregate and the parse/chunk models it owns."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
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


class IndexingStep(StrEnum):
    """Where a document is while `indexing`; shown to people as the ingestion timeline."""

    CHUNKING = "chunking"
    EMBEDDING = "embedding"
    STORING = "storing"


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
class DocumentMetadata:
    """What the datasheet says about itself, read by the parser. Every field is optional:
    a datasheet without a printed revision simply has none."""

    manufacturer: str | None = None
    part_family: str | None = None
    document_number: str | None = None
    revision: str | None = None  # as printed and normalized, e.g. "Rev. 6", "Rev. 20-2"
    published: str | None = None  # as printed, e.g. "August 2018" or "2018-08-15"


@dataclass(frozen=True, slots=True)
class ParseProgress:
    """How far the parser is while a document is `parsing`."""

    pages_done: int
    pages_total: int

    def __post_init__(self) -> None:
        if self.pages_total < 1 or not 0 <= self.pages_done <= self.pages_total:
            raise ValueError("progress needs 0 <= pages_done <= pages_total and pages_total >= 1")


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
    metadata: DocumentMetadata = field(default_factory=DocumentMetadata)
    progress: ParseProgress | None = None  # only while parsing
    step: IndexingStep | None = None  # only while indexing
    failed_stage: str | None = None  # the `stage` the document was in when it failed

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
        return self._to(
            DocumentStatus.PARSING, error=None, progress=None, step=None, failed_stage=None
        )

    def report_progress(self, pages_done: int, pages_total: int) -> Document:
        """Parser progress; only meaningful (and only allowed) while `parsing`."""
        if self.status is not DocumentStatus.PARSING:
            raise IllegalTransitionError(f"progress cannot be reported while {self.status}")
        return replace(self, progress=ParseProgress(pages_done, pages_total))

    def report_step(self, step: IndexingStep) -> Document:
        """Which indexing step is running; only allowed while `indexing`."""
        if self.status is not DocumentStatus.INDEXING:
            raise IllegalTransitionError(f"a step cannot be reported while {self.status}")
        return replace(self, step=step)

    def start_indexing(self, page_count: int, metadata: DocumentMetadata | None = None) -> Document:
        if page_count < 1:
            raise ValueError("page_count must be >= 1")
        return self._to(
            DocumentStatus.INDEXING,
            page_count=page_count,
            metadata=metadata if metadata is not None else self.metadata,
            progress=None,
            step=None,
        )

    def mark_ready(self) -> Document:
        return self._to(DocumentStatus.READY, step=None)

    def mark_failed(self, error: str) -> Document:
        if not error.strip():
            raise ValueError("a failed document needs an error message")
        return self._to(
            DocumentStatus.FAILED,
            error=error,
            progress=None,
            step=None,
            failed_stage=self.stage,
        )

    def requeue(self) -> Document:
        return self._to(
            DocumentStatus.QUEUED, error=None, progress=None, step=None, failed_stage=None
        )

    @property
    def stage(self) -> str:
        """The finest-grained stage: the indexing step while indexing, else the status."""
        if self.status is DocumentStatus.INDEXING and self.step is not None:
            return self.step.value
        return self.status.value

    @property
    def is_searchable(self) -> bool:
        return self.status is DocumentStatus.READY

    @property
    def display_title(self) -> str:
        """The name shown to people and written into chunk headers: part family or filename."""
        return self.metadata.part_family or self.filename


class ElementKind(StrEnum):
    HEADING = "heading"
    TEXT = "text"
    LIST_ITEM = "list_item"
    TABLE = "table"
    FIGURE = "figure"
    CAPTION = "caption"
    FORMULA = "formula"
    FOOTNOTE = "footnote"
    PAGE_FURNITURE = "page_furniture"  # headers/footers; dropped before chunking


@dataclass(frozen=True, slots=True)
class TableData:
    """A table as a grid. Spanning cells are already expanded: a value that covered
    several rows or columns is repeated in each of them, so every row is complete.

    `row_notes[i]` holds the footnote texts that belong to `rows[i]` (empty tuple when
    none); `row_notes` is either empty or as long as `rows`.
    """

    header_rows: tuple[tuple[str, ...], ...]
    rows: tuple[tuple[str, ...], ...]
    row_notes: tuple[tuple[str, ...], ...] = ()

    def __post_init__(self) -> None:
        if self.row_notes and len(self.row_notes) != len(self.rows):
            raise ValueError("row_notes must be empty or have one entry per row")

    def notes_for(self, row: int) -> tuple[str, ...]:
        return self.row_notes[row] if self.row_notes else ()

    def with_notes(self, row_notes: tuple[tuple[str, ...], ...]) -> TableData:
        return replace(self, row_notes=row_notes)

    def to_markdown(self) -> str:
        """Pipe table; stacked header rows share one header line, and a final `Notes`
        column appears only when some row has notes."""
        width = max((len(r) for r in (*self.header_rows, *self.rows)), default=0)
        if width == 0:
            return ""

        def pad(row: tuple[str, ...]) -> tuple[str, ...]:
            return row + ("",) * (width - len(row))

        has_notes = any(self.row_notes)
        header = tuple(
            " ".join(dict.fromkeys(part for part in column if part))
            for column in zip(*(pad(r) for r in self.header_rows), strict=True)
        ) or pad(())
        lines = [_md_row(header + (("Notes",) if has_notes else ()))]
        lines.append(_md_row(("---",) * (width + int(has_notes))))
        for i, row in enumerate(self.rows):
            cells = pad(row)
            if has_notes:
                cells += ("; ".join(self.notes_for(i)),)
            lines.append(_md_row(cells))
        return "\n".join(lines)


def _md_row(cells: tuple[str, ...]) -> str:
    return "| " + " | ".join(c.replace("|", "\\|").replace("\n", " ") for c in cells) + " |"


@dataclass(frozen=True, slots=True)
class Element:
    """One layout element produced by a parser. Tables carry markdown in `text`,
    rendered from `table` when it is set."""

    kind: ElementKind
    text: str
    provenance: tuple[Provenance, ...]
    section_path: tuple[str, ...] = ()
    label: str | None = None  # e.g. "Table 2", "Figure 7"
    source: ContentSource = ContentSource.TEXT_LAYER
    table: TableData | None = None  # set for tables the parser could read as a grid


@dataclass(frozen=True, slots=True)
class StoredElement:
    """An element as the repository returns it: with the id it was stored under."""

    id: UUID
    element: Element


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
