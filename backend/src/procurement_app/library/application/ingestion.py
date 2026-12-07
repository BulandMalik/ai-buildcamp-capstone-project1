"""Worker use case: claim one ingestion job and walk its document through the lifecycle.

queued -> parsing (the parser runs, progress is saved) -> indexing -> ready. Parsing stores
the cleaned elements and the document metadata; indexing chunks them, embeds the chunks and
writes chunks, vectors and keyword tokens, so a document is searchable only once it is
`ready`. The job's `app_tid` (the upload's id) is bound for the whole run, so every log
line, KPI and SQL comment of this ingestion carries it.

`documents.error` is shown to users, so it only ever holds one of the fixed messages
below; the exception text goes to the log and `jobs.last_error`.
"""

from __future__ import annotations

import logging
import math
from collections import Counter

from procurement_app.library.application.ports import (
    BlobStore,
    ChunkRepository,
    ClaimedJob,
    DocumentGoneError,
    DocumentParser,
    DocumentRepository,
    ElementRepository,
    Embedder,
    JobQueue,
    KeywordIndex,
    ParseFailedError,
    ParseTimeoutError,
    ProgressCallback,
    VectorIndex,
)
from procurement_app.library.application.published import blob_key
from procurement_app.library.domain.chunking import chunk_elements
from procurement_app.library.domain.models import (
    Document,
    DocumentMetadata,
    DocumentStatus,
    Element,
    IllegalTransitionError,
    IndexingStep,
    ParsedDocument,
)
from procurement_app.library.domain.parsing import (
    attach_footnotes,
    drop_page_furniture,
    extract_metadata,
    keep_valid,
    merge_continued_tables,
    strip_nul,
)
from procurement_app.shared import kpis
from procurement_app.shared.kernel import ContentSource
from procurement_app.shared.telemetry import (
    NoopTelemetry,
    Outcome,
    Telemetry,
    bind_app_tid,
    measured,
    new_app_tid,
)

logger = logging.getLogger(__name__)

JOB_KIND = "ingest"
MAX_ERROR_CHARS = 500

INTERNAL_ERROR = "processing failed because of an internal error"
CHANGED_DURING_PROCESSING = "the document changed while it was being processed"
STORAGE_ERROR = "processing failed because storage or the database was unavailable"
PARSE_FAILED = "the PDF could not be parsed"
WORKER_STOPPED = "processing stopped unexpectedly on every attempt; the file was not processed"
WORKER_STOPPED_ERROR_TYPE = "WorkerStopped"  # KPI error_type for jobs given up after crashes


def user_message(exc: Exception) -> str:
    """The fixed, user-safe text stored in `documents.error` for a failure."""
    if isinstance(exc, IllegalTransitionError):
        return CHANGED_DURING_PROCESSING
    if isinstance(exc, ParseTimeoutError):
        minutes = max(1, math.ceil(exc.timeout_s / 60))
        unit = "minute" if minutes == 1 else "minutes"
        return f"parsing took longer than {minutes} {unit} and was stopped"
    if isinstance(exc, ParseFailedError):
        return PARSE_FAILED
    if isinstance(exc, OSError):  # includes ConnectionError and file errors
        return STORAGE_ERROR
    return INTERNAL_ERROR


# The same file fails the same way, so these end the job at once instead of being retried.
_FINAL_ERRORS = (ParseTimeoutError, ParseFailedError)


class ProcessNextJob:
    def __init__(
        self,
        documents: DocumentRepository,
        queue: JobQueue,
        parser: DocumentParser,
        elements: ElementRepository,
        blobs: BlobStore,
        chunks: ChunkRepository,
        vectors: VectorIndex,
        keywords: KeywordIndex,
        embedder: Embedder,
        telemetry: Telemetry | None = None,
        *,
        max_attempts: int,
        chunk_max_chars: int = 1200,
        chunk_overlap_chars: int = 200,
    ) -> None:
        self._documents = documents
        self._queue = queue
        self._parser = parser
        self._elements = elements
        self._blobs = blobs
        self._chunks = chunks
        self._vectors = vectors
        self._keywords = keywords
        self._embedder = embedder
        self._t = telemetry or NoopTelemetry()
        self._max_attempts = max_attempts
        self._chunk_max_chars = chunk_max_chars
        self._chunk_overlap_chars = chunk_overlap_chars

    def run_once(self) -> bool:
        """Process one job. False when there was nothing to do (the caller should wait)."""
        given_up = self._queue.fail_abandoned(WORKER_STOPPED)
        for abandoned in given_up:
            with bind_app_tid(abandoned.app_tid or new_app_tid()):
                self._give_up(abandoned)
        job = self._queue.claim_next()
        if job is None:
            return bool(given_up)
        with bind_app_tid(job.app_tid or new_app_tid()):
            self._process(job)
        return True

    def _process(self, job: ClaimedJob) -> None:
        document = self._documents.get(job.document_id)
        if document is None:
            logger.info("document %s was deleted; dropping its job", job.document_id)
            self._queue.complete(job.job_id)
            return
        logger.info("ingesting document %s (attempt %d)", document.id, job.attempts)
        try:
            self._ingest(document)
        except DocumentGoneError:
            logger.info("document %s was deleted while it was processed", document.id)
            self._queue.complete(job.job_id)
        except Exception as exc:
            self._record_failure(job, exc)
        else:
            self._queue.complete(job.job_id)
            self._t.count(kpis.JOBS, kind=JOB_KIND, outcome=Outcome.SUCCESS)
            logger.info("document %s is ready", document.id)

    def _ingest(self, document: Document) -> None:
        document = self._save(_restart(document).start_parsing())
        parsed = self._parse(document)
        metadata = extract_metadata(strip_nul(list(parsed.elements)))
        elements = self._clean(parsed)
        if not elements:
            logger.warning("document %s: the parser found no elements", document.id)
        self._elements.replace(document.id, elements)
        self._count_results(parsed.page_count, elements)
        if document.page_count not in (None, parsed.page_count):
            logger.warning(
                "document %s: the upload check counted %s pages, the parser %d; using the parser's",
                document.id,
                document.page_count,
                parsed.page_count,
            )
        document = self._save(document.start_indexing(parsed.page_count, metadata))
        document = self._index(document, metadata, elements)
        self._save(document.mark_ready())

    def _index(
        self, document: Document, metadata: DocumentMetadata, elements: list[Element]
    ) -> Document:
        """Chunk, embed and store, saving the step before each so the UI can show it. No
        elements means no chunks: the old ones are cleared and the embedder is not called.
        Raises DocumentGoneError when the document is deleted meanwhile (the chunk and
        vector rows reference it)."""
        title = document.display_title
        document = self._report_step(document, IndexingStep.CHUNKING)
        with measured(self._t, kpis.INGEST_STAGE_RUNS, kpis.INGEST_STAGE_DURATION, stage="chunk"):
            chunks = chunk_elements(
                document.id,
                title,
                elements,
                max_chars=self._chunk_max_chars,
                overlap_chars=self._chunk_overlap_chars,
            )
        document = self._report_step(document, IndexingStep.EMBEDDING)
        with measured(self._t, kpis.INGEST_STAGE_RUNS, kpis.INGEST_STAGE_DURATION, stage="embed"):
            vectors = self._embedder.embed_documents([c.embed_text for c in chunks])
        gone = False
        with measured(
            self._t, kpis.INGEST_STAGE_RUNS, kpis.INGEST_STAGE_DURATION, stage="index"
        ) as m:
            try:
                document = self._report_step(document, IndexingStep.STORING)
                self._chunks.replace(document.id, chunks)
                self._vectors.upsert(
                    document.id, [c.id for c in chunks], vectors, self._embedder.model_name
                )
                self._keywords.index(document.id, chunks)
            except DocumentGoneError:
                m.outcome, gone = "cancelled", True
        if gone:
            raise DocumentGoneError(str(document.id))
        logger.info("document %s: indexed %d chunks", document.id, len(chunks))
        return document

    def _report_step(self, document: Document, step: IndexingStep) -> Document:
        """Save the step with `update`, which never re-creates a row deleted meanwhile."""
        document = document.report_step(step)
        if not self._documents.update(document):
            raise DocumentGoneError(str(document.id))
        return document

    def _parse(self, document: Document) -> ParsedDocument:
        """Run the parser with progress saved to the document. Raises DocumentGoneError when
        the document is deleted meanwhile (the parser is stopped by the exception)."""
        parsed: ParsedDocument | None = None
        with measured(
            self._t, kpis.INGEST_STAGE_RUNS, kpis.INGEST_STAGE_DURATION, stage="parse"
        ) as m:
            try:
                parsed = self._parser.parse(
                    self._blobs.path(blob_key(document.id)), self._progress_saver(document)
                )
            except DocumentGoneError:
                m.outcome = "cancelled"
        if parsed is None:
            raise DocumentGoneError(str(document.id))
        return parsed

    def _progress_saver(self, document: Document) -> ProgressCallback:
        current = document

        def save_progress(pages_done: int, pages_total: int) -> None:
            nonlocal current
            total = max(1, pages_total)
            current = current.report_progress(min(max(0, pages_done), total), total)
            if not self._documents.update(current):
                raise DocumentGoneError(str(document.id))

        return save_progress

    @staticmethod
    def _clean(parsed: ParsedDocument) -> list[Element]:
        """The fixed order: NUL characters, furniture, continued tables, footnotes, validity."""
        elements = drop_page_furniture(strip_nul(list(parsed.elements)), parsed.page_count)
        elements = merge_continued_tables(elements)
        elements = attach_footnotes(elements)
        elements, dropped = keep_valid(elements, parsed.page_count)
        if dropped:
            logger.warning("dropped %d parsed elements with an invalid page or box", dropped)
        return elements

    def _count_results(self, page_count: int, elements: list[Element]) -> None:
        ocr_pages = {
            p.page for e in elements if e.source is ContentSource.OCR for p in e.provenance
        }
        for ocr, pages in (
            ("true", len(ocr_pages)),
            ("false", max(0, page_count - len(ocr_pages))),
        ):
            if pages:
                self._t.count(kpis.INGEST_PAGES, pages, ocr=ocr)
        by_kind = Counter((e.kind.value, e.source.value) for e in elements)
        for (kind, source), n in by_kind.items():
            self._t.count(kpis.INGEST_ELEMENTS, n, kind=kind, source=source)

    def _save(self, document: Document) -> Document:
        self._documents.save(document)
        return document

    def _record_failure(self, job: ClaimedJob, exc: Exception) -> None:
        detail = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]
        retry = job.attempts < self._max_attempts and not isinstance(exc, _FINAL_ERRORS)
        logger.exception(
            "ingestion of document %s failed (attempt %d of %d)",
            job.document_id,
            job.attempts,
            self._max_attempts,
        )
        current = self._documents.get(job.document_id)
        if current is None:  # deleted while it was running
            self._queue.complete(job.job_id)
            return
        if current.status in (DocumentStatus.READY, DocumentStatus.FAILED):
            current = current.requeue()
        failed = current.mark_failed(user_message(exc))  # keeps the stage it failed in
        self._documents.save(failed.requeue() if retry else failed)
        self._queue.fail(job.job_id, detail, retry=retry)
        self._t.count(
            kpis.JOBS,
            kind=JOB_KIND,
            outcome="retried" if retry else Outcome.FAILURE,
            error_type=type(exc).__name__,
        )

    def _give_up(self, job: ClaimedJob) -> None:
        """The queue already failed this job: its worker died on every attempt."""
        logger.error(
            "document %s: the worker stopped during all %d attempts; giving up",
            job.document_id,
            job.attempts,
        )
        self._t.count(
            kpis.JOBS,
            kind=JOB_KIND,
            outcome=Outcome.FAILURE,
            error_type=WORKER_STOPPED_ERROR_TYPE,
        )
        document = self._documents.get(job.document_id)
        if document is None or document.status in (DocumentStatus.READY, DocumentStatus.FAILED):
            return
        self._documents.save(document.mark_failed(WORKER_STOPPED))


def _restart(document: Document) -> Document:
    """A claimed document normally is `queued`. After a crash it may still say `parsing` or
    `indexing`, and after a re-index request it is `ready` or `failed`: bring it back."""
    if document.status in (DocumentStatus.PARSING, DocumentStatus.INDEXING):
        document = document.mark_failed("the worker stopped before finishing")
    if document.status is not DocumentStatus.QUEUED:
        document = document.requeue()
    return document
