"""Library use cases for the document registry: upload, list, get, file, delete, retry.

Each use case receives its ports through `__init__` and knows nothing about HTTP or SQL.
"""

from __future__ import annotations

import hashlib
import io
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from procurement_app.library.application.ports import (
    BlobStore,
    DocumentRepository,
    DuplicateDocumentError,
    ElementRepository,
    JobQueue,
    PdfInspector,
)
from procurement_app.library.application.published import DocumentNotFoundError, blob_key
from procurement_app.library.domain.models import (
    Document,
    DocumentStatus,
    ElementKind,
    StoredElement,
)
from procurement_app.library.domain.upload import (
    EncryptedPdfError,
    TooManyPagesError,
    UploadRejectedError,
    check_pdf_bytes,
    display_filename,
)
from procurement_app.shared import kpis
from procurement_app.shared.telemetry import (
    NoopTelemetry,
    Outcome,
    Telemetry,
    current_or_new_app_tid,
    measured,
)

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class UploadResult:
    document: Document
    duplicate: bool  # True when identical bytes were uploaded before


class UploadDocument:
    """Validate, deduplicate by SHA-256, store the blob, register the document, enqueue a job.

    Order matters: nothing is written until the file passed every check, and a failure
    after the first write removes what was written, so a rejected or failed upload leaves
    no row, no job and no blob behind.
    """

    def __init__(
        self,
        documents: DocumentRepository,
        blobs: BlobStore,
        queue: JobQueue,
        inspector: PdfInspector,
        telemetry: Telemetry | None = None,
        *,
        max_bytes: int,
        max_pages: int,
        clock: Callable[[], datetime] = _utc_now,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._documents = documents
        self._blobs = blobs
        self._queue = queue
        self._inspector = inspector
        self._t = telemetry or NoopTelemetry()
        self._max_bytes = max_bytes
        self._max_pages = max_pages
        self._clock = clock
        self._new_id = new_id

    def execute(self, filename: str | None, data: bytes) -> UploadResult:
        """Raises an UploadRejectedError subclass for a file that must not be stored."""
        try:
            page_count = self._validate(data)
        except UploadRejectedError as exc:
            self._t.count(kpis.UPLOADS, outcome="rejected", error_type=type(exc).__name__)
            raise
        except Exception as exc:
            self._t.count(kpis.UPLOADS, outcome=Outcome.FAILURE, error_type=type(exc).__name__)
            raise
        with measured(self._t, kpis.UPLOADS) as m:
            result = self._register(display_filename(filename), data, page_count)
            m.outcome = "duplicate" if result.duplicate else "accepted"
        return result

    def _validate(self, data: bytes) -> int:
        check_pdf_bytes(data, self._max_bytes)
        info = self._inspector.inspect(data)
        if info.encrypted:
            raise EncryptedPdfError("the PDF is encrypted; upload an unprotected copy")
        if info.page_count > self._max_pages:
            raise TooManyPagesError(
                f"the PDF has {info.page_count} pages; the limit is {self._max_pages}"
            )
        return info.page_count

    def _register(self, filename: str, data: bytes, page_count: int) -> UploadResult:
        sha256 = hashlib.sha256(data).hexdigest()
        existing = self._documents.find_by_sha256(sha256)
        if existing is not None:
            return UploadResult(existing, duplicate=True)

        app_tid = current_or_new_app_tid()
        document = Document.register(
            self._new_id(),
            filename,
            sha256,
            self._clock(),
            created_app_tid=app_tid,
            page_count=page_count,
        )
        key = blob_key(document.id)
        self._blobs.put(key, io.BytesIO(data))
        try:
            self._documents.save(document)
        except DuplicateDocumentError:
            # A concurrent upload of the same bytes won the race: use its document.
            self._discard_blob(key)
            winner = self._documents.find_by_sha256(sha256)
            if winner is None:
                raise
            return UploadResult(winner, duplicate=True)
        except Exception:
            self._discard_blob(key)
            raise
        try:
            self._queue.enqueue(document.id, app_tid)
        except Exception:
            self._discard_blob(key)
            self._documents.delete(document.id)
            raise
        return UploadResult(document, duplicate=False)

    def _discard_blob(self, key: str) -> None:
        try:
            self._blobs.delete(key)
        except OSError:
            logger.exception("could not remove blob %s after a failed upload", key)


class ListDocuments:
    def __init__(self, documents: DocumentRepository) -> None:
        self._documents = documents

    def execute(self) -> list[Document]:
        return self._documents.list()


class GetDocument:
    def __init__(self, documents: DocumentRepository) -> None:
        self._documents = documents

    def execute(self, document_id: UUID) -> Document:
        document = self._documents.get(document_id)
        if document is None:
            raise DocumentNotFoundError(str(document_id))
        return document


class ListElements:
    """The parsed elements of a document, optionally of one page and/or some kinds."""

    def __init__(self, documents: DocumentRepository, elements: ElementRepository) -> None:
        self._documents = documents
        self._elements = elements

    def execute(
        self,
        document_id: UUID,
        page: int | None = None,
        kinds: frozenset[ElementKind] | None = None,
    ) -> list[StoredElement]:
        if self._documents.get(document_id) is None:
            raise DocumentNotFoundError(str(document_id))
        return self._elements.list(document_id, page, kinds)


@dataclass(frozen=True, slots=True)
class StoredFile:
    path: Path
    filename: str  # display name only


class GetDocumentFile:
    """The original PDF of any existing document, whatever its status: the viewer may
    show it while ingestion is still running. (`DocumentFiles` in `published.py` stays
    ready-only for the other contexts.)"""

    def __init__(self, documents: DocumentRepository, blobs: BlobStore) -> None:
        self._documents = documents
        self._blobs = blobs

    def execute(self, document_id: UUID) -> StoredFile:
        document = self._documents.get(document_id)
        if document is None:
            raise DocumentNotFoundError(str(document_id))
        return StoredFile(self._blobs.path(blob_key(document_id)), document.filename)


class DeleteDocument:
    """Remove the row (its jobs go with it by cascade), then the blob."""

    def __init__(self, documents: DocumentRepository, blobs: BlobStore) -> None:
        self._documents = documents
        self._blobs = blobs

    def execute(self, document_id: UUID) -> None:
        if self._documents.get(document_id) is None:
            raise DocumentNotFoundError(str(document_id))
        self._documents.delete(document_id)
        try:
            self._blobs.delete(blob_key(document_id))
        except OSError:
            # The document is gone for the user; an orphan blob is only wasted disk.
            logger.exception("document %s deleted but its blob could not be removed", document_id)


class DocumentNotRetryableError(Exception):
    """Raised when a retry is requested for a document that has not failed."""


class RetryDocument:
    """Put a `failed` document back in the queue: requeue it, then enqueue a new job that
    carries the request's app_tid. If the job cannot be enqueued the document is saved as
    failed again, so it never sits `queued` without a job."""

    def __init__(
        self,
        documents: DocumentRepository,
        queue: JobQueue,
        telemetry: Telemetry | None = None,
    ) -> None:
        self._documents = documents
        self._queue = queue
        self._t = telemetry or NoopTelemetry()

    def execute(self, document_id: UUID) -> Document:
        """Raises DocumentNotFoundError, or DocumentNotRetryableError unless `failed`."""
        document = self._documents.get(document_id)
        if document is None:
            self._t.count(kpis.RETRIES, outcome="rejected")
            raise DocumentNotFoundError(str(document_id))
        if document.status is not DocumentStatus.FAILED:
            self._t.count(kpis.RETRIES, outcome="rejected")
            raise DocumentNotRetryableError(
                f"only a failed document can be retried; this one is {document.status}"
            )
        with measured(self._t, kpis.RETRIES) as m:
            queued = document.requeue()
            self._documents.save(queued)
            try:
                self._queue.enqueue(document_id, current_or_new_app_tid())
            except Exception:
                self._documents.save(document)  # back to failed, with its error and stage
                raise
            m.outcome = "accepted"
        return queued
