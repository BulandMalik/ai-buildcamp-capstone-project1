"""Library ports. Adapters in `library/adapters/outbound/` implement these.

Retrieval storage is split into three small ports so each can be replaced alone:
- ChunkRepository: system of record for chunk text + metadata (Postgres).
- VectorIndex: nearest-neighbour search over embeddings (pgvector, FAISS, Qdrant, ...).
- KeywordIndex: exact-token search (Postgres full-text, BM25 library, ...).
Fusion of the two rankings is a pure domain rule (`domain/retrieval.py`).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import BinaryIO, Protocol
from uuid import UUID

from procurement_app.library.domain.models import (
    Chunk,
    Document,
    ElementKind,
    FigureDescription,
    ParsedDocument,
)
from procurement_app.shared.kernel import BBox

Ranked = list[tuple[UUID, float]]  # (chunk id, engine-specific score), best first


class DocumentParser(Protocol):
    """Turns a PDF into layout elements with normalized page/bbox provenance.

    OCR of raster regions happens inside the parser adapter, using the configured
    OCR engine (local RapidOCR/Tesseract, the vision model, or Azure Document
    Intelligence).
    """

    def parse(self, pdf_path: Path) -> ParsedDocument: ...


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


class DocumentRepository(Protocol):
    def save(self, document: Document) -> None:
        """Insert or update the whole aggregate."""
        ...

    def get(self, document_id: UUID) -> Document | None: ...

    def find_by_sha256(self, sha256: str) -> Document | None: ...

    def list(self) -> list[Document]: ...

    def delete(self, document_id: UUID) -> None: ...


class ChunkRepository(Protocol):
    def replace(self, document_id: UUID, chunks: Sequence[Chunk]) -> None:
        """Atomically replace all chunks of a document."""
        ...

    def get_many(self, chunk_ids: Sequence[UUID]) -> list[Chunk]:
        """Chunks for the ids that exist, in the order given."""
        ...

    def delete_document(self, document_id: UUID) -> None: ...


class VectorIndex(Protocol):
    def upsert(
        self,
        document_id: UUID,
        chunk_ids: Sequence[UUID],
        vectors: Sequence[Sequence[float]],
        embedding_model: str,
    ) -> None: ...

    def delete_document(self, document_id: UUID) -> None: ...

    def search(self, vector: Sequence[float], document_ids: Sequence[UUID], limit: int) -> Ranked:
        """Nearest chunks among `document_ids` only."""
        ...


class KeywordIndex(Protocol):
    def index(self, document_id: UUID, chunks: Sequence[Chunk]) -> None: ...

    def delete_document(self, document_id: UUID) -> None: ...

    def search(self, text: str, document_ids: Sequence[UUID], limit: int) -> Ranked: ...


class JobQueue(Protocol):
    def enqueue(self, document_id: UUID) -> None: ...

    def claim_next(self) -> UUID | None:
        """Return the next document id to ingest, or None. Never hands one job out twice."""
        ...

    def complete(self, document_id: UUID, *, error: str | None = None) -> None: ...


class BlobStore(Protocol):
    def put(self, key: str, data: BinaryIO) -> None: ...

    def path(self, key: str) -> Path:
        """Local filesystem path for parsers and renderers that need a file."""
        ...

    def delete(self, key: str) -> None: ...
