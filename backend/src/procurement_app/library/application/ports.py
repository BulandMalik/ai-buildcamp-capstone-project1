"""Library ports. Adapters in `library/adapters/outbound/` implement these.

Retrieval storage is split into three small ports so each can be replaced alone:
- ChunkRepository: system of record for chunk text + metadata (Postgres).
- VectorIndex: nearest-neighbour search over embeddings (pgvector, FAISS, Qdrant, ...).
- KeywordIndex: exact-token search (Postgres full-text, BM25 library, ...).
Fusion of the two rankings is a pure domain rule (`domain/retrieval.py`).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol
from uuid import UUID

from procurement_app.library.domain.models import (
    Chunk,
    Document,
    Element,
    ElementKind,
    FigureDescription,
    ParsedDocument,
    StoredElement,
)
from procurement_app.shared.kernel import BBox

Ranked = list[tuple[UUID, float]]  # (chunk id, engine-specific score), best first


class ParseTimeoutError(Exception):
    """The parser ran longer than its time limit and was stopped."""

    def __init__(self, timeout_s: int) -> None:
        super().__init__(f"parsing exceeded {timeout_s} s and was stopped")
        self.timeout_s = timeout_s


class ParseFailedError(Exception):
    """The parser could not produce a result (crash, out of memory, unreadable PDF).
    The same file would fail the same way, so the job is not retried."""


class DocumentGoneError(Exception):
    """The document was deleted while a job was working on it."""


# Called by a parser with (pages_done, pages_total) as it advances.
ProgressCallback = Callable[[int, int], None]


class DocumentParser(Protocol):
    """Turns a PDF into layout elements with normalized page/bbox provenance.

    OCR of raster regions happens inside the parser adapter, using the configured
    OCR engine (local RapidOCR or Tesseract; others may follow).

    Raises ParseTimeoutError when it exceeds its time limit and ParseFailedError when it
    cannot parse the file. Exceptions raised by `on_progress` propagate and stop the parse.
    """

    def parse(
        self, pdf_path: Path, on_progress: ProgressCallback | None = None
    ) -> ParsedDocument: ...


class Embedder(Protocol):
    @property
    def model_name(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class ImageDescriber(Protocol):
    """Vision model that turns a figure/picture/table image into searchable text."""

    def describe(self, image_png: bytes, kind: ElementKind, context: str) -> FigureDescription: ...


class PageImageRenderer(Protocol):
    def render_region(self, pdf_path: Path, page: int, bbox: BBox, dpi: int) -> bytes:
        """PNG bytes of the region, rendered from the original PDF."""
        ...


class DuplicateDocumentError(Exception):
    """`DocumentRepository.save` found another document with the same sha256."""


class DocumentRepository(Protocol):
    def save(self, document: Document) -> None:
        """Insert or update the whole aggregate.

        Raises DuplicateDocumentError when a *different* document already has this sha256.
        """
        ...

    def get(self, document_id: UUID) -> Document | None: ...

    def find_by_sha256(self, sha256: str) -> Document | None: ...

    def update(self, document: Document) -> bool:
        """UPDATE an existing row only. False when the row is gone (deleted meanwhile), so a
        progress save never brings a deleted document back. `save` stays the upsert."""
        ...

    def list(self) -> list[Document]: ...

    def delete(self, document_id: UUID) -> None: ...


class ElementRepository(Protocol):
    """Parsed layout elements of a document (Postgres `elements`)."""

    def replace(self, document_id: UUID, elements: Sequence[Element]) -> None:
        """Atomically replace all elements of a document, keeping their order.

        Raises DocumentGoneError if the document no longer exists.
        """
        ...

    def list(
        self,
        document_id: UUID,
        page: int | None = None,
        kinds: frozenset[ElementKind] | None = None,
    ) -> list[StoredElement]:
        """Elements in reading order; `page` keeps those that touch that page."""
        ...


class ChunkRepository(Protocol):
    def replace(self, document_id: UUID, chunks: Sequence[Chunk]) -> None:
        """Atomically replace all chunks of a document."""
        ...

    def get_many(self, chunk_ids: Sequence[UUID]) -> list[Chunk]:
        """Chunks for the ids that exist, in the order given."""
        ...

    def delete_document(self, document_id: UUID) -> None: ...


class VectorIndex(Protocol):
    """Ids and vectors only. Every adapter passes `tests/vector_index_contract.py`."""

    def upsert(
        self,
        document_id: UUID,
        chunk_ids: Sequence[UUID],
        vectors: Sequence[Sequence[float]],
        embedding_model: str,
    ) -> None:
        """Replace all vectors of the document (delete, then insert), so a re-run is
        idempotent. `embedding_model` is stored with them.

        Raises ValueError when `chunk_ids` and `vectors` differ in length and
        DocumentGoneError when the document no longer exists.
        """
        ...

    def delete_document(self, document_id: UUID) -> None: ...

    def search(self, vector: Sequence[float], document_ids: Sequence[UUID], limit: int) -> Ranked:
        """Nearest chunks among `document_ids` only, best (highest cosine similarity)
        first. No documents or `limit < 1` give an empty list."""
        ...

    def embedding_models(self) -> set[str]:
        """The embedding models the stored vectors were made with (empty when none)."""
        ...


class KeywordIndex(Protocol):
    def index(self, document_id: UUID, chunks: Sequence[Chunk]) -> None: ...

    def delete_document(self, document_id: UUID) -> None: ...

    def search(self, text: str, document_ids: Sequence[UUID], limit: int) -> Ranked: ...


@dataclass(frozen=True, slots=True)
class PdfInfo:
    """What the inspector reads from the bytes. `encrypted` is true when the file has a
    security handler, even if it opens without a password."""

    page_count: int
    encrypted: bool = False


class PdfInspector(Protocol):
    def inspect(self, data: bytes) -> PdfInfo:
        """Page count and encryption flag.

        Raises CorruptPdfError for bytes that are not a loadable PDF and EncryptedPdfError
        for a file that cannot be opened without a password.
        """
        ...


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    job_id: UUID
    document_id: UUID
    app_tid: str | None  # the upload's id; the worker binds it while processing
    attempts: int  # including this claim, so the first run has attempts == 1


class JobQueue(Protocol):
    def enqueue(self, document_id: UUID, app_tid: str) -> None: ...

    def claim_next(self) -> ClaimedJob | None:
        """The next queued (or abandoned `running`) job, or None. Two callers never
        receive the same job. An abandoned job that already used all its attempts is never
        handed out again; `fail_abandoned` takes it."""
        ...

    def fail_abandoned(self, error: str) -> list[ClaimedJob]:
        """Mark abandoned `running` jobs that used all their attempts (their worker died
        every time) as failed with `error`, and return them. Two callers never receive the
        same job."""
        ...

    def complete(self, job_id: UUID) -> None: ...

    def fail(self, job_id: UUID, error: str, *, retry: bool) -> None:
        """Record the error; with `retry` the job becomes claimable again, else it is final."""
        ...


class BlobStore(Protocol):
    def put(self, key: str, data: BinaryIO) -> None: ...

    def path(self, key: str) -> Path:
        """Local filesystem path for parsers and renderers that need a file."""
        ...

    def delete(self, key: str) -> None: ...
