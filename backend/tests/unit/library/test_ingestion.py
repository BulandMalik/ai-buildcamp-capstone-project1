from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from procurement_app.bootstrap.telemetry import JsonFormatter
from procurement_app.library.application.ingestion import (
    CHANGED_DURING_PROCESSING,
    INTERNAL_ERROR,
    STORAGE_ERROR,
    WORKER_STOPPED,
    ProcessNextJob,
)
from procurement_app.library.application.ports import ClaimedJob
from procurement_app.library.domain.models import (
    Document,
    DocumentStatus,
    IllegalTransitionError,
    ParsedDocument,
)
from procurement_app.shared import kpis
from procurement_app.shared.telemetry import current_app_tid
from tests.fakes import (
    FakeBlobStore,
    FakeChunkRepository,
    FakeDocumentRepository,
    FakeElementRepository,
    FakeEmbedder,
    FakeJobQueue,
    FakeKeywordIndex,
    FakeParser,
    FakeVectorIndex,
    RecordingTelemetry,
)

TID = "d" * 32


class TidRecordingRepo(FakeDocumentRepository):
    """Remembers the app_tid that was bound at every save."""

    def __init__(self) -> None:
        super().__init__()
        self.tids: list[str | None] = []

    def save(self, document: Document) -> None:
        self.tids.append(current_app_tid())
        super().save(document)


class Env:
    def __init__(self, repo: FakeDocumentRepository | None = None, max_attempts: int = 2) -> None:
        self.repo = repo or FakeDocumentRepository()
        self.queue = FakeJobQueue(max_attempts=max_attempts)
        self.telemetry = RecordingTelemetry()
        self.parser = FakeParser(ParsedDocument(page_count=5, elements=()))
        self.elements = FakeElementRepository(self.repo)
        self.blobs = FakeBlobStore(Path("blobs"))
        self.chunks = FakeChunkRepository(self.repo)
        self.vectors = FakeVectorIndex(self.repo)
        self.keywords = FakeKeywordIndex()
        self.embedder = FakeEmbedder()
        self.worker = self._worker(max_attempts)

    def _worker(self, max_attempts: int) -> ProcessNextJob:
        return ProcessNextJob(
            self.repo,
            self.queue,
            self.parser,
            self.elements,
            self.blobs,
            self.chunks,
            self.vectors,
            self.keywords,
            self.embedder,
            self.telemetry,
            max_attempts=max_attempts,
        )

    def add(
        self,
        *,
        page_count: int | None = 5,
        status: DocumentStatus | None = None,
        broken: bool = False,
    ) -> Document:
        """Register a document and queue its job. `broken` makes the parser raise."""
        if broken:
            self.parser.error = ValueError("no page count")
        doc = Document.register(
            uuid4(),
            "a.pdf",
            uuid4().hex * 2,
            datetime.now(UTC),
            created_app_tid=TID,
            page_count=page_count,
        )
        if status is DocumentStatus.PARSING:
            doc = doc.start_parsing()
        elif status is DocumentStatus.INDEXING:
            doc = doc.start_parsing().start_indexing(doc.page_count or 1)
        self.repo.save(doc)
        self.queue.enqueue(doc.id, TID)
        return doc

    def outcomes(self) -> list[dict[str, str]]:
        return self.telemetry.labels_of(kpis.JOBS)


def test_empty_queue_returns_false() -> None:
    env = Env()
    assert env.worker.run_once() is False
    assert env.telemetry.records == []


def test_job_walks_the_document_to_ready() -> None:
    env = Env()
    doc = env.add(page_count=5)

    assert env.worker.run_once() is True

    ready = env.repo.get(doc.id)
    assert ready is not None and ready.status is DocumentStatus.READY
    assert ready.page_count == 5 and ready.error is None and ready.created_app_tid == TID
    assert env.queue.of(doc.id)[0].status == "done"
    assert env.outcomes() == [{"kind": "ingest", "outcome": "success"}]
    assert env.worker.run_once() is False


class StageRecordingRepo(FakeDocumentRepository):
    """Remembers the `stage` of every saved or updated document, in order."""

    def __init__(self) -> None:
        super().__init__()
        self.stages: list[str] = []

    def save(self, document: Document) -> None:
        self.stages.append(document.stage)
        super().save(document)

    def update(self, document: Document) -> bool:
        self.stages.append(document.stage)
        return super().update(document)


def test_the_stage_goes_through_every_step_in_order() -> None:
    repo = StageRecordingRepo()
    env = Env(repo)
    doc = env.add()
    repo.stages.clear()

    env.worker.run_once()

    # saves and updates in order; the parser fake reports progress, which stays "parsing"
    stages = [s for i, s in enumerate(repo.stages) if i == 0 or s != repo.stages[i - 1]]
    assert stages == ["parsing", "indexing", "chunking", "embedding", "storing", "ready"]
    ready = repo.get(doc.id)
    assert ready is not None and ready.step is None and ready.failed_stage is None


@pytest.mark.parametrize("step", ["chunking", "embedding", "storing"])
def test_a_failure_keeps_the_stage_it_happened_in(step: str) -> None:
    env = Env(max_attempts=1)
    doc = env.add()
    boom = RuntimeError("boom")
    if step == "chunking":
        env.worker._chunk_max_chars = 0  # chunking rejects this
    elif step == "embedding":

        def fail_embedding(texts: object) -> list[list[float]]:
            raise boom

        env.embedder.embed_documents = fail_embedding  # type: ignore[method-assign]
    else:

        def fail_storing(*args: object, **kwargs: object) -> None:
            raise boom

        env.chunks.replace = fail_storing  # type: ignore[method-assign]

    env.worker.run_once()

    failed = env.repo.get(doc.id)
    assert failed is not None and failed.status is DocumentStatus.FAILED
    assert failed.failed_stage == step and failed.error == INTERNAL_ERROR


def test_a_parse_failure_records_parsing_as_the_failed_stage() -> None:
    env = Env(max_attempts=1)
    doc = env.add(broken=True)
    env.worker.run_once()
    failed = env.repo.get(doc.id)
    assert failed is not None and failed.failed_stage == "parsing"


def test_a_failed_reindex_of_a_ready_document_records_its_stage() -> None:
    env = Env(max_attempts=1)
    doc = env.add()
    env.worker.run_once()  # ready
    env.parser.error = ValueError("broken now")
    env.queue.enqueue(doc.id, TID)
    env.worker.run_once()
    failed = env.repo.get(doc.id)
    assert failed is not None and failed.failed_stage == "parsing"


def test_a_document_deleted_between_steps_completes_the_job() -> None:
    class DeletingRepo(FakeDocumentRepository):
        def update(self, document: Document) -> bool:
            if document.step is not None and document.step.value == "embedding":
                self.docs.pop(document.id, None)
            return super().update(document)

    env = Env(DeletingRepo())
    doc = env.add()
    env.worker.run_once()
    assert env.repo.get(doc.id) is None
    assert env.queue.of(doc.id)[0].status == "done"
    assert env.chunks.chunks == {} and env.outcomes() == []


def test_upload_tid_is_bound_for_every_save_and_restored_after() -> None:
    repo = TidRecordingRepo()
    env = Env(repo)
    env.add()
    assert current_app_tid() is None

    env.worker.run_once()

    assert repo.tids[-3:] == [TID, TID, TID]  # parsing, indexing, ready
    assert current_app_tid() is None


def test_log_lines_of_the_job_carry_the_upload_tid() -> None:
    lines: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(JsonFormatter().format(record))  # runs inside the job's tid binding

    logger = logging.getLogger("procurement_app.library.application.ingestion")
    handler = Capture()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        env = Env()
        env.add()
        env.worker.run_once()
    finally:
        logger.removeHandler(handler)

    assert lines and all(f'"app_tid": "{TID}"' in line for line in lines)


def test_failure_log_lines_also_carry_the_upload_tid() -> None:
    lines: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(JsonFormatter().format(record))

    logger = logging.getLogger("procurement_app.library.application.ingestion")
    handler = Capture()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        env = Env(max_attempts=1)
        env.add(broken=True)  # the parser raises
        env.worker.run_once()
    finally:
        logger.removeHandler(handler)

    failed = [line for line in lines if "failed" in line]
    assert failed and all(f'"app_tid": "{TID}"' in line for line in lines)


def test_job_kpi_labels_carry_no_ids_or_tids() -> None:
    env = Env(max_attempts=2)
    ok = env.add()
    env.worker.run_once()  # success
    bad = env.add(broken=True)
    env.worker.run_once()  # retried
    env.worker.run_once()  # failure

    forbidden = {str(ok.id), str(bad.id), TID, *(str(j.job_id) for j in env.queue.jobs)}
    values = [v for labels in env.outcomes() for v in labels.values()]
    assert set(values) <= {"ingest", "success", "retried", "failure", "ValueError"}
    assert not forbidden & set(values)
    assert [o["outcome"] for o in env.outcomes()] == ["success", "retried", "failure"]


def test_job_without_a_tid_gets_a_fresh_one() -> None:
    seen: list[str | None] = []

    class Repo(FakeDocumentRepository):
        def save(self, document: Document) -> None:
            seen.append(current_app_tid())
            super().save(document)

    class NoTidQueue(FakeJobQueue):
        def claim_next(self) -> ClaimedJob | None:
            job = super().claim_next()
            return job and ClaimedJob(job.job_id, job.document_id, None, job.attempts)

    env = Env(Repo())
    env.queue = NoTidQueue()
    env.worker = env._worker(2)
    env.add()
    env.worker.run_once()
    in_job = seen[1:]  # the first save is the test's own setup
    assert len(in_job) == 3 and in_job[0] is not None and len(set(in_job)) == 1


def test_failure_is_retried_once_then_final() -> None:
    env = Env(max_attempts=2)
    doc = env.add(broken=True)  # the parser raises: no page count

    assert env.worker.run_once() is True  # attempt 1 -> retried
    after_first = env.repo.get(doc.id)
    assert after_first is not None and after_first.status is DocumentStatus.QUEUED
    assert after_first.error is None
    assert env.queue.of(doc.id)[0].status == "queued"
    assert "no page count" in (env.queue.of(doc.id)[0].last_error or "")

    assert env.worker.run_once() is True  # attempt 2 -> failure
    final = env.repo.get(doc.id)
    assert final is not None and final.status is DocumentStatus.FAILED
    assert final.error == INTERNAL_ERROR  # the exception text stays in the job and the log
    assert env.queue.of(doc.id)[0].status == "failed"
    assert "no page count" in (env.queue.of(doc.id)[0].last_error or "")

    assert env.worker.run_once() is False
    assert env.outcomes() == [
        {"kind": "ingest", "outcome": "retried", "error_type": "ValueError"},
        {"kind": "ingest", "outcome": "failure", "error_type": "ValueError"},
    ]


def test_transient_error_then_success() -> None:
    class FlakyRepo(FakeDocumentRepository):
        failures_left = 1

        def save(self, document: Document) -> None:
            if document.status is DocumentStatus.INDEXING and self.failures_left:
                self.failures_left -= 1
                raise ConnectionError("db hiccup")
            super().save(document)

    env = Env(FlakyRepo())
    doc = env.add()

    env.worker.run_once()
    env.worker.run_once()

    ready = env.repo.get(doc.id)
    assert ready is not None and ready.status is DocumentStatus.READY
    assert [o["outcome"] for o in env.outcomes()] == ["retried", "success"]


def test_max_attempts_of_one_fails_immediately() -> None:
    env = Env(max_attempts=1)
    doc = env.add(broken=True)
    env.worker.run_once()
    failed = env.repo.get(doc.id)
    assert failed is not None and failed.status is DocumentStatus.FAILED
    assert env.outcomes()[0]["outcome"] == "failure"


def test_job_for_a_deleted_document_is_dropped() -> None:
    env = Env()
    doc = env.add()
    env.repo.delete(doc.id)

    assert env.worker.run_once() is True

    assert env.queue.of(doc.id)[0].status == "done"
    assert env.outcomes() == []


def test_document_deleted_while_failing_completes_the_job() -> None:
    class DeletingRepo(FakeDocumentRepository):
        def save(self, document: Document) -> None:
            if document.status is DocumentStatus.INDEXING:
                self.docs.pop(document.id)
                raise ConnectionError("gone")
            super().save(document)

    env = Env(DeletingRepo())
    doc = env.add()
    env.worker.run_once()
    assert env.queue.of(doc.id)[0].status == "done"
    assert env.outcomes() == []


@pytest.mark.parametrize("status", [DocumentStatus.PARSING, DocumentStatus.INDEXING])
def test_job_reclaimed_after_a_worker_crash_still_finishes(status: DocumentStatus) -> None:
    env = Env()
    doc = env.add(status=status)
    env.worker.run_once()
    done = env.repo.get(doc.id)
    assert done is not None and done.status is DocumentStatus.READY


@pytest.mark.parametrize("status", [DocumentStatus.READY, DocumentStatus.FAILED])
def test_reindex_of_a_finished_document_runs_again(status: DocumentStatus) -> None:
    env = Env()
    doc = env.add()
    env.worker.run_once()  # ready
    if status is DocumentStatus.FAILED:
        doc = (env.repo.get(doc.id) or doc).requeue().start_parsing().mark_failed("x")
        env.repo.save(doc)
    env.queue.enqueue(doc.id, TID)

    env.worker.run_once()

    again = env.repo.get(doc.id)
    assert again is not None and again.status is DocumentStatus.READY


def test_failure_detail_in_the_job_is_truncated() -> None:
    class Repo(FakeDocumentRepository):
        def save(self, document: Document) -> None:
            if document.status is DocumentStatus.PARSING:
                raise RuntimeError("x" * 5000)
            super().save(document)

    env = Env(Repo(), max_attempts=1)
    doc = env.add()
    env.worker.run_once()
    failed = env.repo.get(doc.id)
    assert failed is not None and failed.error == INTERNAL_ERROR
    assert len(env.queue.of(doc.id)[0].last_error or "") == 500


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (RuntimeError("/srv/data/blobs/x.pdf: SELECT * FROM documents"), INTERNAL_ERROR),
        (ValueError("secret detail"), INTERNAL_ERROR),
        (ConnectionError("db host 10.0.0.5 refused"), STORAGE_ERROR),
        (FileNotFoundError("/srv/data/blobs/x.pdf"), STORAGE_ERROR),
        (IllegalTransitionError("ready -> parsing"), CHANGED_DURING_PROCESSING),
    ],
    ids=["runtime", "value", "connection", "file", "transition"],
)
def test_document_error_is_a_fixed_message_never_the_exception_text(
    error: Exception, message: str
) -> None:
    class Repo(FakeDocumentRepository):
        def save(self, document: Document) -> None:
            if document.status is DocumentStatus.PARSING:
                raise error
            super().save(document)

    env = Env(Repo(), max_attempts=1)
    doc = env.add()
    env.worker.run_once()

    failed = env.repo.get(doc.id)
    assert failed is not None and failed.error == message
    assert str(error) not in failed.error
    assert str(error) in (env.queue.of(doc.id)[0].last_error or "")


def _crash(env: Env, doc: Document) -> None:
    """The worker claimed the job, moved the document on, then died without a word."""
    job = env.queue.of(doc.id)[0]
    assert env.queue.claim_next() is not None
    saved = env.repo.get(doc.id)
    assert saved is not None
    env.repo.save(saved.start_parsing())
    job.stale = True


def test_a_job_that_crashes_the_worker_every_time_is_given_up() -> None:
    env = Env(max_attempts=2)
    doc = env.add()

    _crash(env, doc)  # attempt 1 dies
    claimed = env.queue.claim_next()  # reclaimed after the stale timeout: attempt 2
    assert claimed is not None and claimed.attempts == 2
    env.queue.of(doc.id)[0].stale = True  # attempt 2 dies as well

    assert env.worker.run_once() is True

    job = env.queue.of(doc.id)[0]
    assert job.status == "failed" and job.attempts == 2 and job.last_error == WORKER_STOPPED
    failed = env.repo.get(doc.id)
    assert failed is not None and failed.status is DocumentStatus.FAILED
    assert failed.error == WORKER_STOPPED
    assert env.outcomes() == [
        {"kind": "ingest", "outcome": "failure", "error_type": "WorkerStopped"}
    ]
    assert env.worker.run_once() is False  # never handed out again


def test_a_crashed_job_with_attempts_left_is_retried_and_finishes() -> None:
    env = Env(max_attempts=2)
    doc = env.add()
    _crash(env, doc)

    assert env.worker.run_once() is True

    ready = env.repo.get(doc.id)
    assert ready is not None and ready.status is DocumentStatus.READY
    assert env.queue.of(doc.id)[0].attempts == 2
    assert env.outcomes() == [{"kind": "ingest", "outcome": "success"}]


def test_giving_up_binds_the_upload_tid_and_still_processes_the_next_job() -> None:
    repo = TidRecordingRepo()
    env = Env(repo, max_attempts=1)
    crashed = env.add()
    _crash(env, crashed)
    healthy = env.add()
    repo.tids.clear()

    assert env.worker.run_once() is True

    assert (env.repo.get(crashed.id) or crashed).status is DocumentStatus.FAILED
    assert (env.repo.get(healthy.id) or healthy).status is DocumentStatus.READY
    assert repo.tids == [TID] * 4  # failed, then parsing, indexing, ready


def test_giving_up_a_deleted_document_only_counts_the_failure() -> None:
    env = Env(max_attempts=1)
    doc = env.add()
    _crash(env, doc)
    env.repo.delete(doc.id)

    assert env.worker.run_once() is True

    assert env.queue.of(doc.id)[0].status == "failed"
    assert [o["outcome"] for o in env.outcomes()] == ["failure"]
