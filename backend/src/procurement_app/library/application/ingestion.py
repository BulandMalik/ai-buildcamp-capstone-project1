"""Worker use case: claim one ingestion job and walk its document through the lifecycle.

Phase 1 has no parser yet, so the walk goes straight to `ready`; phases 2 and 3 add the
real work between the transitions. The job's `app_tid` (the upload's id) is bound for the
whole run, so every log line, KPI and SQL comment of this ingestion carries it.

`documents.error` is shown to users, so it only ever holds one of the fixed messages
below; the exception text goes to the log and `jobs.last_error`.
"""

from __future__ import annotations

import logging

from procurement_app.library.application.ports import ClaimedJob, DocumentRepository, JobQueue
from procurement_app.library.domain.models import (
    Document,
    DocumentStatus,
    IllegalTransitionError,
)
from procurement_app.shared import kpis
from procurement_app.shared.telemetry import (
    NoopTelemetry,
    Outcome,
    Telemetry,
    bind_app_tid,
    new_app_tid,
)

logger = logging.getLogger(__name__)

JOB_KIND = "ingest"
MAX_ERROR_CHARS = 500

INTERNAL_ERROR = "processing failed because of an internal error"
CHANGED_DURING_PROCESSING = "the document changed while it was being processed"
STORAGE_ERROR = "processing failed because storage or the database was unavailable"
WORKER_STOPPED = "processing stopped unexpectedly on every attempt; the file was not processed"
WORKER_STOPPED_ERROR_TYPE = "WorkerStopped"  # KPI error_type for jobs given up after crashes


def user_message(exc: Exception) -> str:
    """The fixed, user-safe text stored in `documents.error` for a failure."""
    if isinstance(exc, IllegalTransitionError):
        return CHANGED_DURING_PROCESSING
    if isinstance(exc, OSError):  # includes ConnectionError and file errors
        return STORAGE_ERROR
    return INTERNAL_ERROR


class ProcessNextJob:
    def __init__(
        self,
        documents: DocumentRepository,
        queue: JobQueue,
        telemetry: Telemetry | None = None,
        *,
        max_attempts: int,
    ) -> None:
        self._documents = documents
        self._queue = queue
        self._t = telemetry or NoopTelemetry()
        self._max_attempts = max_attempts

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
        except Exception as exc:
            self._record_failure(job, exc)
        else:
            self._queue.complete(job.job_id)
            self._t.count(kpis.JOBS, kind=JOB_KIND, outcome=Outcome.SUCCESS)
            logger.info("document %s is ready", document.id)

    def _ingest(self, document: Document) -> None:
        document = self._save(_restart(document).start_parsing())
        if document.page_count is None:
            raise ValueError("the document has no page count")
        document = self._save(document.start_indexing(document.page_count))
        self._save(document.mark_ready())

    def _save(self, document: Document) -> Document:
        self._documents.save(document)
        return document

    def _record_failure(self, job: ClaimedJob, exc: Exception) -> None:
        detail = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]
        retry = job.attempts < self._max_attempts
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
        failed = _restart(current).mark_failed(user_message(exc))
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
