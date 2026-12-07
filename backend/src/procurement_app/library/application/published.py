"""Library's published use cases: the only things other contexts may call.

Other contexts never import this module. They declare their own port, and
`bootstrap` passes these objects in, which works because Protocols are structural.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from procurement_app.library.application.ports import (
    BlobStore,
    ChunkRepository,
    DocumentRepository,
    Embedder,
    KeywordIndex,
    VectorIndex,
)
from procurement_app.library.domain.retrieval import reciprocal_rank_fusion
from procurement_app.shared import kpis
from procurement_app.shared.kernel import (
    DocumentNotFoundError,
    DocumentNotReadyError,
    Passage,
)
from procurement_app.shared.telemetry import NoopTelemetry, Telemetry, measured

__all__ = [
    "DocumentFiles",
    "DocumentNotFoundError",  # defined in shared.kernel; re-exported for existing callers
    "DocumentNotReadyError",
    "ListReadyDocuments",
    "ReadyDocument",
    "SearchPassages",
    "blob_key",
]


def blob_key(document_id: UUID) -> str:
    """Blobs are keyed by id, never by the uploaded filename."""
    return f"documents/{document_id}.pdf"


@dataclass(frozen=True, slots=True)
class SearchPassages:
    """Hybrid search: vector + keyword rankings fused with RRF, hydrated from the repo.

    Works unchanged with any VectorIndex (pgvector, FAISS, Qdrant) and KeywordIndex.
    """

    embedder: Embedder
    vectors: VectorIndex
    keywords: KeywordIndex
    chunks: ChunkRepository
    documents: DocumentRepository
    candidates: int = 30
    telemetry: Telemetry = field(default_factory=NoopTelemetry)

    def search(self, question: str, document_ids: Sequence[UUID], limit: int) -> list[Passage]:
        with measured(self.telemetry, kpis.SEARCHES, kpis.SEARCH_DURATION) as m:
            found = self._search(question, document_ids, limit)
            m.outcome = "hit" if found else "empty"
        return found

    def _search(self, question: str, document_ids: Sequence[UUID], limit: int) -> list[Passage]:
        ready = [d for d in document_ids if (doc := self.documents.get(d)) and doc.is_searchable]
        if not ready or not question.strip():
            return []
        n = max(self.candidates, limit)
        dense = self.vectors.search(self.embedder.embed_query(question), ready, n)
        sparse = self.keywords.search(question, ready, n)
        fused = reciprocal_rank_fusion([[i for i, _ in dense], [i for i, _ in sparse]], limit)
        scores = dict(fused)
        return [
            Passage(c.document_id, c.text, c.provenance, c.section_path, scores[c.id], c.source)
            for c in self.chunks.get_many([i for i, _ in fused])
        ]


@dataclass(frozen=True, slots=True)
class ReadyDocument:
    """What the assistant may say about a selected document: no file names, no statuses."""

    document_id: UUID
    title: str
    revision: str | None
    page_count: int


@dataclass(frozen=True, slots=True)
class ListReadyDocuments:
    """The catalog view for the qa context: only documents that are ready, in the order given."""

    documents: DocumentRepository

    def execute(self, document_ids: Sequence[UUID]) -> list[ReadyDocument]:
        found: list[ReadyDocument] = []
        for document_id in document_ids:
            doc = self.documents.get(document_id)
            if doc is None or not doc.is_searchable or doc.page_count is None:
                continue
            found.append(
                ReadyDocument(
                    document_id=doc.id,
                    title=doc.display_title,
                    revision=doc.metadata.revision,
                    page_count=doc.page_count,
                )
            )
        return found


@dataclass(frozen=True, slots=True)
class DocumentFiles:
    documents: DocumentRepository
    blobs: BlobStore

    def pdf_path(self, document_id: UUID) -> Path:
        doc = self.documents.get(document_id)
        if doc is None:
            raise DocumentNotFoundError(str(document_id))
        if not doc.is_searchable:
            raise DocumentNotReadyError(f"{document_id} is {doc.status}")
        return self.blobs.path(blob_key(document_id))
