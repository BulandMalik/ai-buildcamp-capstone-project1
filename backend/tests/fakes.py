"""In-memory fakes for every port, grouped by context. Prefer these over mocks.

The assignments at the bottom make mypy prove each fake satisfies its Protocol,
so a port change breaks the fake at type-check time.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO
from uuid import UUID, uuid4

from procurement_app.diagram.application import ports as diagram_ports
from procurement_app.library.adapters.outbound.pdfium.renderer import PdfiumRenderer
from procurement_app.library.application import ports as library_ports
from procurement_app.library.domain.models import (
    Chunk,
    Document,
    Element,
    ElementKind,
    FigureDescription,
    ParsedDocument,
    StoredElement,
)
from procurement_app.qa.application import ports as qa_ports
from procurement_app.qa.domain.models import ChatMessage
from procurement_app.qa.domain.scope import ScopeDecision, Topic
from procurement_app.shared.kernel import (
    BBox,
    DocumentNotFoundError,
    DocumentNotReadyError,
    PageOutOfRangeError,
    Passage,
)
from procurement_app.shared.telemetry import Kpi, Telemetry, check_labels

# ---------------------------------------------------------------- library


@dataclass
class FakeParser:
    """Returns `result`, reporting `progress` steps first; raises `error` when set.

    `before_finish` runs after the progress reports and before the result is returned, so a
    test can change the world mid-parse (e.g. delete the document).
    """

    result: ParsedDocument
    error: Exception | None = None
    progress: list[tuple[int, int]] = field(default_factory=list)
    before_finish: Callable[[], None] | None = None
    paths: list[Path] = field(default_factory=list)

    def parse(
        self, pdf_path: Path, on_progress: library_ports.ProgressCallback | None = None
    ) -> ParsedDocument:
        self.paths.append(pdf_path)
        for done, total in self.progress:
            if on_progress is not None:
                on_progress(done, total)
        if self.before_finish is not None:
            self.before_finish()
        if self.error is not None:
            raise self.error
        return self.result


@dataclass
class FakeEmbedder:
    """Deterministic embeddings from a hash, so equal texts get equal vectors."""

    dim: int = 8
    calls: int = 0

    @property
    def model_name(self) -> str:
        return "fake-embedder"

    @property
    def dimension(self) -> int:
        return self.dim

    def _vec(self, text: str) -> list[float]:
        self.calls += 1
        digest = hashlib.sha256(text.encode()).digest()
        return [digest[i % len(digest)] / 255 for i in range(self.dim)]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


@dataclass
class FakeDocumentRepository:
    docs: dict[UUID, Document] = field(default_factory=dict)

    def save(self, document: Document) -> None:
        other = self.find_by_sha256(document.sha256)
        if other is not None and other.id != document.id:
            raise library_ports.DuplicateDocumentError(document.sha256)
        self.docs[document.id] = document

    def get(self, document_id: UUID) -> Document | None:
        return self.docs.get(document_id)

    def find_by_sha256(self, sha256: str) -> Document | None:
        return next((d for d in self.docs.values() if d.sha256 == sha256), None)

    def update(self, document: Document) -> bool:
        if document.id not in self.docs:
            return False
        self.docs[document.id] = document
        return True

    def list(self) -> list[Document]:
        return sorted(self.docs.values(), key=lambda d: d.created_at)

    def delete(self, document_id: UUID) -> None:
        self.docs.pop(document_id, None)


@dataclass
class FakeElementRepository:
    """Same contract as PgElementRepository. With `documents` set, replacing the elements
    of a document that is not in it raises DocumentGoneError (the foreign key)."""

    documents: FakeDocumentRepository | None = None
    rows: dict[UUID, list[StoredElement]] = field(default_factory=dict)

    def replace(self, document_id: UUID, elements: Sequence[Element]) -> None:
        if self.documents is not None and self.documents.get(document_id) is None:
            raise library_ports.DocumentGoneError(str(document_id))
        self.rows[document_id] = [StoredElement(uuid4(), e) for e in elements]

    def list(
        self,
        document_id: UUID,
        page: int | None = None,
        kinds: frozenset[ElementKind] | None = None,
    ) -> list[StoredElement]:
        return [
            s
            for s in self.rows.get(document_id, [])
            if (page is None or any(p.page == page for p in s.element.provenance))
            and (kinds is None or s.element.kind in kinds)
        ]


@dataclass
class FakeChunkRepository:
    """Same contract as PgChunkRepository. With `documents` set, replacing the chunks of a
    document that is not in it raises DocumentGoneError (the foreign key)."""

    documents: FakeDocumentRepository | None = None
    chunks: dict[UUID, Chunk] = field(default_factory=dict)

    def replace(self, document_id: UUID, chunks: Sequence[Chunk]) -> None:
        if self.documents is not None and self.documents.get(document_id) is None:
            raise library_ports.DocumentGoneError(str(document_id))
        self.delete_document(document_id)
        self.chunks.update({c.id: c for c in chunks})

    def get_many(self, chunk_ids: Sequence[UUID]) -> list[Chunk]:
        return [self.chunks[i] for i in chunk_ids if i in self.chunks]

    def delete_document(self, document_id: UUID) -> None:
        self.chunks = {k: c for k, c in self.chunks.items() if c.document_id != document_id}


@dataclass
class FakeVectorIndex:
    """Brute-force cosine search, like the pgvector adapter. Passes the shared contract.

    With `documents` set, upserting for a document that is not in it raises
    DocumentGoneError (the foreign key of the Postgres adapter).
    """

    documents: FakeDocumentRepository | None = None
    rows: dict[UUID, tuple[UUID, list[float]]] = field(default_factory=dict)
    models: dict[UUID, str] = field(default_factory=dict)  # document id -> embedding model

    def upsert(
        self,
        document_id: UUID,
        chunk_ids: Sequence[UUID],
        vectors: Sequence[Sequence[float]],
        embedding_model: str,
    ) -> None:
        if len(chunk_ids) != len(vectors):
            raise ValueError("chunk_ids and vectors differ in length")
        if self.documents is not None and self.documents.get(document_id) is None:
            raise library_ports.DocumentGoneError(str(document_id))
        self.delete_document(document_id)
        self.rows.update(
            {i: (document_id, list(v)) for i, v in zip(chunk_ids, vectors, strict=True)}
        )
        if chunk_ids:
            self.models[document_id] = embedding_model

    def delete_document(self, document_id: UUID) -> None:
        self.rows = {k: r for k, r in self.rows.items() if r[0] != document_id}
        self.models.pop(document_id, None)

    def search(
        self, vector: Sequence[float], document_ids: Sequence[UUID], limit: int
    ) -> list[tuple[UUID, float]]:
        scored = [
            (cid, _cosine(vector, v)) for cid, (doc, v) in self.rows.items() if doc in document_ids
        ]
        return sorted(scored, key=lambda s: s[1], reverse=True)[: max(0, limit)]

    def embedding_models(self) -> set[str]:
        return set(self.models.values())


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


@dataclass
class FakeKeywordIndex:
    """Term-overlap scoring; stands in for Postgres full-text or BM25."""

    docs: dict[UUID, list[Chunk]] = field(default_factory=dict)

    def index(self, document_id: UUID, chunks: Sequence[Chunk]) -> None:
        self.docs[document_id] = list(chunks)

    def delete_document(self, document_id: UUID) -> None:
        self.docs.pop(document_id, None)

    def search(
        self, text: str, document_ids: Sequence[UUID], limit: int
    ) -> list[tuple[UUID, float]]:
        terms = set(text.lower().split())
        scored = [
            (c.id, float(len(terms & set(c.embed_text.lower().split()))))
            for d in document_ids
            for c in self.docs.get(d, [])
        ]
        hits = [s for s in scored if s[1] > 0]
        return sorted(hits, key=lambda s: s[1], reverse=True)[:limit]


@dataclass
class FakeImageDescriber:
    result: FigureDescription = field(
        default_factory=lambda: FigureDescription("Pinout, bottom view", "VDD 10 CLK 6 GND 5")
    )

    def describe(self, image_png: bytes, kind: ElementKind, context: str) -> FigureDescription:
        return self.result


@dataclass
class FakeJob:
    job_id: UUID
    document_id: UUID
    app_tid: str
    status: str = "queued"  # queued | running | done | failed
    attempts: int = 0
    last_error: str | None = None
    stale: bool = False  # `running` past stale_after_s: its worker died


def _claimed(job: FakeJob) -> library_ports.ClaimedJob:
    return library_ports.ClaimedJob(job.job_id, job.document_id, job.app_tid, job.attempts)


@dataclass
class FakeJobQueue:
    """Same observable behaviour as PgJobQueue: FIFO claims, attempts counted per claim.

    Set `stale=True` on a `running` job to simulate a worker that died while holding it.
    """

    jobs: list[FakeJob] = field(default_factory=list)
    max_attempts: int = 2

    def enqueue(self, document_id: UUID, app_tid: str) -> None:
        self.jobs.append(FakeJob(uuid4(), document_id, app_tid))

    def _abandoned(self, job: FakeJob) -> bool:
        return job.status == "running" and job.stale

    def claim_next(self) -> library_ports.ClaimedJob | None:
        job = next(
            (
                j
                for j in self.jobs
                if j.status == "queued" or (self._abandoned(j) and j.attempts < self.max_attempts)
            ),
            None,
        )
        if job is None:
            return None
        job.status, job.attempts, job.stale = "running", job.attempts + 1, False
        return _claimed(job)

    def fail_abandoned(self, error: str) -> list[library_ports.ClaimedJob]:
        given_up = [j for j in self.jobs if self._abandoned(j) and j.attempts >= self.max_attempts]
        for job in given_up:
            job.status, job.last_error, job.stale = "failed", error, False
        return [_claimed(j) for j in given_up]

    def _get(self, job_id: UUID) -> FakeJob:
        return next(j for j in self.jobs if j.job_id == job_id)

    def complete(self, job_id: UUID) -> None:
        self._get(job_id).status = "done"

    def fail(self, job_id: UUID, error: str, *, retry: bool) -> None:
        job = self._get(job_id)
        job.status, job.last_error = ("queued" if retry else "failed"), error

    def of(self, document_id: UUID) -> list[FakeJob]:
        return [j for j in self.jobs if j.document_id == document_id]


@dataclass
class FakePdfInspector:
    """Returns `info`, or raises `error` (a rejection such as CorruptPdfError) when set."""

    info: library_ports.PdfInfo = field(default_factory=lambda: library_ports.PdfInfo(3))
    error: Exception | None = None
    calls: int = 0

    def inspect(self, data: bytes) -> library_ports.PdfInfo:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.info


@dataclass
class FakeBlobStore:
    root: Path
    blobs: dict[str, bytes] = field(default_factory=dict)

    def put(self, key: str, data: BinaryIO) -> None:
        self.blobs[key] = data.read()

    def path(self, key: str) -> Path:
        return self.root / key

    def delete(self, key: str) -> None:
        self.blobs.pop(key, None)


# ---------------------------------------------------------------- qa


@dataclass
class FakePassageSearch:
    passages: list[Passage] = field(default_factory=list)

    def search(self, question: str, document_ids: Sequence[UUID], limit: int) -> list[Passage]:
        return [p for p in self.passages if p.document_id in document_ids][:limit]


@dataclass
class FakeChatModel:
    reply: str = "The answer [1]."

    def stream(self, messages: Sequence[ChatMessage]) -> Iterator[str]:
        yield from self.reply.split(" ")


# ---------------------------------------------------------------- diagram


@dataclass
class FakeFileLocator:
    """Paths under `root`; ids in `missing` or `not_ready` raise like Library's DocumentFiles."""

    root: Path
    missing: set[UUID] = field(default_factory=set)
    not_ready: set[UUID] = field(default_factory=set)

    def pdf_path(self, document_id: UUID) -> Path:
        if document_id in self.missing:
            raise DocumentNotFoundError(str(document_id))
        if document_id in self.not_ready:
            raise DocumentNotReadyError(str(document_id))
        return self.root / f"{document_id}.pdf"


@dataclass
class FakePageRenderer:
    png: bytes = b"\x89PNG\r\n\x1a\n"
    words: str = ""
    page_count: int | None = None  # when set, pages outside 1..page_count raise
    renders: list[tuple[int, BBox, int]] = field(default_factory=list)  # page, bbox, dpi

    def render_region(self, pdf_path: Path, page: int, bbox: BBox, dpi: int) -> bytes:
        self._check(page)
        self.renders.append((page, bbox, dpi))
        return self.png

    def words_in_region(self, pdf_path: Path, page: int, bbox: BBox) -> str:
        self._check(page)
        return self.words

    def _check(self, page: int) -> None:
        if self.page_count is not None and not 1 <= page <= self.page_count:
            raise PageOutOfRangeError(f"page {page} is outside 1..{self.page_count}")


@dataclass
class FakeVisionModel:
    reply: str = "Pin 6 is CLK."
    error: Exception | None = None
    calls: list[tuple[bytes, str, str]] = field(default_factory=list)  # image, question, context

    def ask(self, image_png: bytes, question: str, context: str) -> str:
        self.calls.append((image_png, question, context))
        if self.error is not None:
            raise self.error
        return self.reply


@dataclass
class FakeScopeClassifier:
    topic: Topic = Topic.COMPONENT_SPECS
    calls: int = 0

    def classify(self, question: str, history: Sequence[ChatMessage]) -> ScopeDecision:
        self.calls += 1
        return ScopeDecision(topic=self.topic, reason="fake")


@dataclass
class FakeDocumentCatalog:
    entries: list[qa_ports.LibraryEntry] = field(default_factory=list)

    def list_ready(self, document_ids: Sequence[UUID]) -> list[qa_ports.LibraryEntry]:
        return [e for e in self.entries if e.document_id in document_ids]


@dataclass
class FakeRegionAnswerer:
    reply: str = "The curve crosses 1 A at about 0.55 V."
    error: Exception | None = None
    asked: list[str] = field(default_factory=list)

    def answer(self, document_id: UUID, page: int, bbox: BBox, question: str) -> str:
        self.asked.append(question)
        if self.error is not None:
            raise self.error
        return self.reply


# Static conformance checks (mypy fails if a fake drifts from its port).
_tmp = Path("/tmp")  # noqa: S108
_l1: library_ports.DocumentParser = FakeParser(ParsedDocument(page_count=0, elements=()))
_l2: library_ports.Embedder = FakeEmbedder()
_l3: library_ports.DocumentRepository = FakeDocumentRepository()
_l3e: library_ports.ElementRepository = FakeElementRepository()
_l4: library_ports.ChunkRepository = FakeChunkRepository()
_l4v: library_ports.VectorIndex = FakeVectorIndex()
_l4k: library_ports.KeywordIndex = FakeKeywordIndex()
_l7: library_ports.ImageDescriber = FakeImageDescriber()
_l8: library_ports.PageImageRenderer = FakePageRenderer()
_l5: library_ports.JobQueue = FakeJobQueue()
_l9: library_ports.PdfInspector = FakePdfInspector()
_l6: library_ports.BlobStore = FakeBlobStore(root=_tmp)
_q1: qa_ports.PassageSearch = FakePassageSearch()
_q2: qa_ports.ChatModel = FakeChatModel()
_q3: qa_ports.ScopeClassifier = FakeScopeClassifier()
_q4: qa_ports.DocumentCatalog = FakeDocumentCatalog()
_q5: qa_ports.RegionQuestionAnswerer = FakeRegionAnswerer()
_d1: diagram_ports.DocumentFileLocator = FakeFileLocator(root=_tmp)
_d2: diagram_ports.PageRenderer = FakePageRenderer()
_d3: diagram_ports.VisionModel = FakeVisionModel()
# The real pdfium adapter serves both renderer ports (library's and diagram's).
_l8r: library_ports.PageImageRenderer = PdfiumRenderer()
_d2r: diagram_ports.PageRenderer = PdfiumRenderer()


# ---------------------------------------------------------------- telemetry
@dataclass
class RecordingTelemetry:
    """Keeps every KPI record; validates labels like the real exporters do."""

    records: list[tuple[str, float, dict[str, str]]] = field(default_factory=list)

    def count(self, kpi: Kpi, value: float = 1, /, **labels: str) -> None:
        check_labels(kpi, labels)
        self.records.append((kpi.name, value, labels))

    def observe(self, kpi: Kpi, value: float, /, **labels: str) -> None:
        check_labels(kpi, labels)
        self.records.append((kpi.name, value, labels))

    def labels_of(self, kpi: Kpi) -> list[dict[str, str]]:
        return [labels for name, _, labels in self.records if name == kpi.name]


_t1: Telemetry = RecordingTelemetry()
