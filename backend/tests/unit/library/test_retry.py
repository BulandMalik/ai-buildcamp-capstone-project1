from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from procurement_app.library.application.documents import DocumentNotRetryableError, RetryDocument
from procurement_app.library.application.published import DocumentNotFoundError
from procurement_app.library.domain.models import Document, DocumentStatus, IndexingStep
from procurement_app.shared import kpis
from procurement_app.shared.telemetry import bind_app_tid
from tests.fakes import FakeDocumentRepository, FakeJobQueue, RecordingTelemetry

TID = "f" * 32


class BrokenQueue(FakeJobQueue):
    def enqueue(self, document_id: UUID, app_tid: str) -> None:
        raise ConnectionError("queue down")


def _failed() -> Document:
    return (
        Document.register(uuid4(), "a.pdf", "a" * 64, datetime.now(UTC))
        .start_parsing()
        .start_indexing(3)
        .report_step(IndexingStep.EMBEDDING)
        .mark_failed("processing failed because of an internal error")
    )


def _retry(
    doc: Document | None, queue: FakeJobQueue | None = None
) -> tuple[RetryDocument, FakeDocumentRepository, FakeJobQueue, RecordingTelemetry]:
    repo, queue, telemetry = FakeDocumentRepository(), queue or FakeJobQueue(), RecordingTelemetry()
    if doc is not None:
        repo.save(doc)
    return RetryDocument(repo, queue, telemetry), repo, queue, telemetry


def test_a_failed_document_is_requeued_with_a_new_job_carrying_the_request_tid() -> None:
    doc = _failed()
    use_case, repo, queue, telemetry = _retry(doc)

    with bind_app_tid(TID):
        result = use_case.execute(doc.id)

    assert result.status is DocumentStatus.QUEUED and result.error is None
    assert result.failed_stage is None
    assert repo.get(doc.id) == result
    assert [(j.document_id, j.app_tid, j.status) for j in queue.jobs] == [(doc.id, TID, "queued")]
    assert telemetry.labels_of(kpis.RETRIES) == [{"outcome": "accepted"}]


def test_an_unknown_document_is_not_found_and_counted_as_rejected() -> None:
    use_case, _, queue, telemetry = _retry(None)
    with pytest.raises(DocumentNotFoundError):
        use_case.execute(uuid4())
    assert queue.jobs == []
    assert telemetry.labels_of(kpis.RETRIES) == [{"outcome": "rejected"}]


@pytest.mark.parametrize("steps", ["queued", "parsing", "indexing", "ready"])
def test_only_a_failed_document_can_be_retried(steps: str) -> None:
    doc = Document.register(uuid4(), "a.pdf", "a" * 64, datetime.now(UTC))
    if steps != "queued":
        doc = doc.start_parsing()
    if steps in ("indexing", "ready"):
        doc = doc.start_indexing(2)
    if steps == "ready":
        doc = doc.mark_ready()
    use_case, repo, queue, telemetry = _retry(doc)

    with pytest.raises(DocumentNotRetryableError):
        use_case.execute(doc.id)

    assert repo.get(doc.id) == doc and queue.jobs == []
    assert telemetry.labels_of(kpis.RETRIES) == [{"outcome": "rejected"}]


def test_when_the_job_cannot_be_enqueued_the_document_stays_failed() -> None:
    doc = _failed()
    use_case, repo, _, telemetry = _retry(doc, BrokenQueue())

    with pytest.raises(ConnectionError):
        use_case.execute(doc.id)

    assert repo.get(doc.id) == doc  # status failed, error and failed_stage intact
    assert telemetry.labels_of(kpis.RETRIES) == [
        {"outcome": "failure", "error_type": "ConnectionError"}
    ]
