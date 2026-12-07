"""PgDocumentRepository, PgJobQueue and the whole upload -> worker flow on real Postgres."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import Connection
from psycopg_pool import ConnectionPool

from procurement_app.library.adapters.outbound.local.blob_store import LocalBlobStore
from procurement_app.library.adapters.outbound.pdfium.inspector import PdfiumInspector
from procurement_app.library.adapters.outbound.pgvector.vector_index import PgVectorIndex
from procurement_app.library.adapters.outbound.postgres.chunks import PgChunkRepository
from procurement_app.library.adapters.outbound.postgres.documents import PgDocumentRepository
from procurement_app.library.adapters.outbound.postgres.elements import PgElementRepository
from procurement_app.library.adapters.outbound.postgres.job_queue import PgJobQueue
from procurement_app.library.adapters.outbound.postgres.keywords import PgKeywordIndex
from procurement_app.library.application.documents import DeleteDocument, UploadDocument
from procurement_app.library.application.ingestion import WORKER_STOPPED, ProcessNextJob
from procurement_app.library.application.ports import DocumentGoneError, DuplicateDocumentError
from procurement_app.library.application.published import blob_key
from procurement_app.library.domain.models import (
    Document,
    DocumentMetadata,
    DocumentStatus,
    Element,
    ElementKind,
    IndexingStep,
    ParsedDocument,
    TableData,
)
from procurement_app.shared import kpis
from procurement_app.shared.kernel import BBox, ContentSource, Provenance
from procurement_app.shared.telemetry import bind_app_tid, new_app_tid
from tests.fakes import FakeEmbedder, FakeParser, FakePdfInspector, RecordingTelemetry
from tests.pdfs import make_pdf

pytestmark = pytest.mark.integration

Pool = ConnectionPool[Connection[Any]]
TID = "f" * 32


def document(sha: str | None = None, **kwargs: Any) -> Document:
    return Document.register(
        uuid4(),
        kwargs.pop("filename", "sit7101.pdf"),
        sha or uuid4().hex * 2,
        kwargs.pop("created_at", datetime.now(UTC)),
        created_app_tid=kwargs.pop("created_app_tid", TID),
        page_count=kwargs.pop("page_count", 16),
    )


def rows(pool: Pool, query: str, *params: Any) -> list[tuple[Any, ...]]:
    with pool.connection() as conn:
        return conn.execute(query, params).fetchall()


def element(
    text: str, page: int = 1, kind: ElementKind = ElementKind.TEXT, **kwargs: Any
) -> Element:
    return Element(kind, text, (Provenance(page, BBox(0.1, 0.2, 0.9, 0.3)),), **kwargs)


# ------------------------------------------------------------------ documents


def test_document_round_trip_and_updates(pool: Pool) -> None:
    repo = PgDocumentRepository(pool)
    doc = document()
    repo.save(doc)

    assert repo.get(doc.id) == doc
    assert repo.find_by_sha256(doc.sha256) == doc
    assert repo.get(uuid4()) is None and repo.find_by_sha256("0" * 64) is None

    failed = doc.start_parsing().mark_failed("parse timeout")
    repo.save(failed)  # same id: update in place
    loaded = repo.get(doc.id)
    assert loaded == failed and loaded.created_app_tid == TID
    assert len(repo.list()) == 1

    ready = failed.requeue().start_parsing().start_indexing(16).mark_ready()
    repo.save(ready)
    assert repo.get(doc.id) == ready and ready.error is None


def test_documents_without_optional_fields_round_trip(pool: Pool) -> None:
    repo = PgDocumentRepository(pool)
    bare = Document.register(uuid4(), "x.pdf", "1" * 64, datetime.now(UTC))
    repo.save(bare)
    assert repo.get(bare.id) == bare and bare.page_count is None and bare.created_app_tid is None


def test_list_is_ordered_by_creation_time(pool: Pool) -> None:
    repo = PgDocumentRepository(pool)
    now = datetime.now(UTC)
    newer = document(created_at=now)
    older = document(created_at=now - timedelta(hours=1))
    repo.save(newer)
    repo.save(older)
    assert [d.id for d in repo.list()] == [older.id, newer.id]


def test_same_sha256_under_another_id_is_a_duplicate(pool: Pool) -> None:
    repo = PgDocumentRepository(pool)
    first = document()
    repo.save(first)
    with pytest.raises(DuplicateDocumentError):
        repo.save(document(sha=first.sha256))
    assert [d.id for d in repo.list()] == [first.id]
    repo.save(first)  # saving the same aggregate again is fine


def test_status_constraint_rejects_unknown_values(pool: Pool) -> None:
    doc = document()
    PgDocumentRepository(pool).save(doc)
    with pytest.raises(psycopg.errors.CheckViolation), pool.connection() as conn:
        conn.execute("UPDATE documents SET status = 'bogus' WHERE id = %s", (doc.id,))


def test_deleting_a_document_cascades_to_its_jobs(pool: Pool) -> None:
    repo, queue = PgDocumentRepository(pool), PgJobQueue(pool, 600, max_attempts=2)
    keep, drop = document(), document()
    repo.save(keep)
    repo.save(drop)
    queue.enqueue(keep.id, TID)
    queue.enqueue(drop.id, TID)

    repo.delete(drop.id)

    assert repo.get(drop.id) is None
    assert [r[0] for r in rows(pool, "SELECT document_id FROM jobs")] == [keep.id]
    repo.delete(drop.id)  # deleting a missing row is a no-op


# ------------------------------------------------------------------ jobs


def test_enqueue_claim_complete(pool: Pool) -> None:
    repo, queue = PgDocumentRepository(pool), PgJobQueue(pool, 600, max_attempts=2)
    doc = document()
    repo.save(doc)
    queue.enqueue(doc.id, TID)

    job = queue.claim_next()

    assert job is not None
    assert (job.document_id, job.app_tid, job.attempts) == (doc.id, TID, 1)
    assert queue.claim_next() is None  # running jobs are not handed out again
    queue.complete(job.job_id)
    assert rows(pool, "SELECT status, locked_at FROM jobs") == [("done", None)]
    assert queue.claim_next() is None


def test_jobs_are_claimed_oldest_first(pool: Pool) -> None:
    repo, queue = PgDocumentRepository(pool), PgJobQueue(pool, 600, max_attempts=2)
    docs = [document() for _ in range(3)]
    for d in docs:
        repo.save(d)
        queue.enqueue(d.id, TID)
    claimed = [queue.claim_next() for _ in range(3)]
    assert [c.document_id for c in claimed if c] == [d.id for d in docs]


def test_failed_job_is_retried_then_final(pool: Pool) -> None:
    repo, queue = PgDocumentRepository(pool), PgJobQueue(pool, 600, max_attempts=2)
    doc = document()
    repo.save(doc)
    queue.enqueue(doc.id, TID)

    first = queue.claim_next()
    assert first is not None
    queue.fail(first.job_id, "boom", retry=True)
    second = queue.claim_next()
    assert second is not None and second.job_id == first.job_id and second.attempts == 2
    queue.fail(second.job_id, "boom again", retry=False)

    assert queue.claim_next() is None
    assert rows(pool, "SELECT status, last_error, attempts FROM jobs") == [
        ("failed", "boom again", 2)
    ]


def test_abandoned_running_job_is_claimed_again_after_the_stale_timeout(pool: Pool) -> None:
    repo, queue = PgDocumentRepository(pool), PgJobQueue(pool, stale_after_s=60, max_attempts=2)
    doc = document()
    repo.save(doc)
    queue.enqueue(doc.id, TID)
    crashed = queue.claim_next()
    assert crashed is not None
    assert queue.claim_next() is None  # fresh lock: still owned by its worker

    with pool.connection() as conn:
        conn.execute("UPDATE jobs SET locked_at = now() - interval '2 minutes'")
    reclaimed = queue.claim_next()

    assert reclaimed is not None and reclaimed.job_id == crashed.job_id
    assert reclaimed.attempts == 2


def _age_running_jobs(pool: Pool) -> None:
    with pool.connection() as conn:
        conn.execute("UPDATE jobs SET locked_at = now() - interval '2 minutes'")


def test_abandoned_job_without_attempts_left_is_failed_not_reclaimed(pool: Pool) -> None:
    repo, queue = PgDocumentRepository(pool), PgJobQueue(pool, stale_after_s=60, max_attempts=2)
    doc = document()
    repo.save(doc)
    queue.enqueue(doc.id, TID)
    assert queue.claim_next() is not None
    _age_running_jobs(pool)
    assert queue.fail_abandoned("stopped") == []  # one attempt left: reclaim it
    second = queue.claim_next()
    assert second is not None and second.attempts == 2
    assert queue.fail_abandoned("stopped") == []  # fresh lock: its worker is alive

    _age_running_jobs(pool)
    assert queue.claim_next() is None
    [given_up] = queue.fail_abandoned("stopped")

    assert given_up == second
    assert rows(pool, "SELECT status, last_error, attempts, locked_at FROM jobs") == [
        ("failed", "stopped", 2, None)
    ]
    assert queue.fail_abandoned("stopped") == [] and queue.claim_next() is None


def test_crash_looping_job_ends_with_a_failed_document(pool: Pool) -> None:
    repo = PgDocumentRepository(pool)
    queue = PgJobQueue(pool, stale_after_s=60, max_attempts=1)
    telemetry = RecordingTelemetry()
    worker = ProcessNextJob(
        repo,
        queue,
        FakeParser(ParsedDocument(page_count=1, elements=())),
        PgElementRepository(pool),
        LocalBlobStore(Path("unused-blobs")),
        PgChunkRepository(pool),
        PgVectorIndex(pool),
        PgKeywordIndex(pool),
        FakeEmbedder(dim=1024),
        telemetry,
        max_attempts=1,
    )
    doc = document()
    repo.save(doc)
    queue.enqueue(doc.id, TID)
    assert queue.claim_next() is not None  # the worker that dies
    repo.save(doc.start_parsing())
    _age_running_jobs(pool)

    assert worker.run_once() is True

    failed = repo.get(doc.id)
    assert failed is not None and failed.status is DocumentStatus.FAILED
    assert failed.error == WORKER_STOPPED
    assert rows(pool, "SELECT status, attempts FROM jobs") == [("failed", 1)]
    assert telemetry.labels_of(kpis.JOBS) == [
        {"kind": "ingest", "outcome": "failure", "error_type": "WorkerStopped"}
    ]
    assert worker.run_once() is False


def test_two_workers_never_claim_the_same_job(pool: Pool) -> None:
    repo = PgDocumentRepository(pool)
    queue = PgJobQueue(pool, 600, max_attempts=2)
    total = 40
    expected = set()
    for _ in range(total):
        doc = document()
        repo.save(doc)
        queue.enqueue(doc.id, TID)
        expected.add(doc.id)

    claims: list[list[UUID]] = [[], []]
    barrier = threading.Barrier(2)

    def worker(index: int) -> None:
        barrier.wait()
        while (job := queue.claim_next()) is not None:
            claims[index].append(job.job_id)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    everything = claims[0] + claims[1]
    assert len(everything) == total
    assert len(set(everything)) == total  # no job went to both workers
    assert {r[0] for r in rows(pool, "SELECT document_id FROM jobs")} == expected
    assert rows(pool, "SELECT count(*) FROM jobs WHERE attempts <> 1") == [(0,)]


# ------------------------------------------------------------------ metadata, progress, elements


def test_metadata_and_progress_round_trip_and_update_never_recreates_a_row(pool: Pool) -> None:
    repo = PgDocumentRepository(pool)
    doc = document().start_parsing()
    repo.save(doc)

    assert repo.update(doc.report_progress(3, 16)) is True
    loaded = repo.get(doc.id)
    assert loaded is not None and loaded.progress is not None
    assert (loaded.progress.pages_done, loaded.progress.pages_total) == (3, 16)

    metadata = DocumentMetadata("onsemi", "ESD5581", "ESD5581/D", "Rev. 6", "August 2018")
    ready = loaded.start_indexing(16, metadata).mark_ready()
    repo.save(ready)
    assert repo.get(doc.id) == ready and ready.progress is None
    assert rows(pool, "SELECT stage_progress FROM documents") == [({},)]

    repo.delete(doc.id)
    assert repo.update(doc.report_progress(4, 16)) is False
    assert repo.get(doc.id) is None


def test_indexing_step_and_failed_stage_round_trip_and_old_rows_still_load(pool: Pool) -> None:
    repo = PgDocumentRepository(pool)
    doc = document().start_parsing().start_indexing(4)
    repo.save(doc)

    embedding = doc.report_step(IndexingStep.EMBEDDING)
    assert repo.update(embedding) is True
    loaded = repo.get(doc.id)
    assert loaded == embedding and loaded.stage == "embedding"
    assert rows(pool, "SELECT stage_progress FROM documents") == [({"step": "embedding"},)]

    failed = embedding.mark_failed("boom")
    repo.save(failed)
    loaded = repo.get(doc.id)
    assert loaded == failed and loaded.failed_stage == "embedding" and loaded.step is None

    repo.save(failed.requeue())
    assert rows(pool, "SELECT stage_progress FROM documents") == [({},)]

    with pool.connection() as conn:  # a row written before this feature, or by a newer one
        conn.execute("UPDATE documents SET stage_progress = '{}'::jsonb")
    old = repo.get(doc.id)
    assert old is not None and old.step is None and old.failed_stage is None
    with pool.connection() as conn:
        conn.execute('UPDATE documents SET stage_progress = \'{"step": "future"}\'::jsonb')
    unknown = repo.get(doc.id)
    assert unknown is not None and unknown.step is None


def test_elements_round_trip_in_reading_order_with_tables_and_filters(pool: Pool) -> None:
    docs, elements = PgDocumentRepository(pool), PgElementRepository(pool)
    doc = document()
    docs.save(doc)
    table = TableData(
        header_rows=(("Pin", "Name"),), rows=(("1", "IO1"), ("2", "GND")), row_notes=((), ("(1)",))
    )
    originals = [
        element("Heading", kind=ElementKind.HEADING, section_path=("Heading",)),
        element("| Pin | Name |", page=2, kind=ElementKind.TABLE, label="Table 1", table=table),
        element("5 V", page=3, source=ContentSource.OCR),
        Element(
            ElementKind.TEXT,
            "spans",
            (Provenance(3, BBox(0.1, 0.8, 0.9, 0.99)), Provenance(4, BBox(0.1, 0.0, 0.9, 0.1))),
        ),
    ]

    elements.replace(doc.id, originals)

    stored = elements.list(doc.id)
    assert [s.element for s in stored] == originals
    assert len({s.id for s in stored}) == 4
    assert [s.element.text for s in elements.list(doc.id, page=3)] == ["5 V", "spans"]
    assert [s.element.text for s in elements.list(doc.id, page=4)] == ["spans"]
    only_tables = elements.list(doc.id, kinds=frozenset({ElementKind.TABLE}))
    assert [s.element.table for s in only_tables] == [table]
    assert elements.list(doc.id, page=9) == []
    assert elements.list(uuid4()) == []


def test_replacing_elements_swaps_the_whole_set_and_rolls_back_on_failure(pool: Pool) -> None:
    docs, elements = PgDocumentRepository(pool), PgElementRepository(pool)
    doc = document()
    docs.save(doc)
    elements.replace(doc.id, [element("old 1"), element("old 2")])

    elements.replace(doc.id, [element("new")])
    assert [s.element.text for s in elements.list(doc.id)] == ["new"]

    bad = Element(ElementKind.TEXT, "x\x00y", (Provenance(1, BBox(0, 0, 1, 1)),))  # NUL in text
    with pytest.raises(psycopg.Error):
        elements.replace(doc.id, [element("fine"), bad])
    assert [s.element.text for s in elements.list(doc.id)] == ["new"]  # old set intact

    elements.replace(doc.id, [])
    assert elements.list(doc.id) == []


def test_elements_for_a_deleted_document_raise_gone_and_delete_cascades(pool: Pool) -> None:
    docs, elements = PgDocumentRepository(pool), PgElementRepository(pool)
    doc = document()
    docs.save(doc)
    elements.replace(doc.id, [element("a")])
    assert rows(pool, "SELECT count(*) FROM elements") == [(1,)]

    docs.delete(doc.id)
    assert rows(pool, "SELECT count(*) FROM elements") == [(0,)]
    with pytest.raises(DocumentGoneError):
        elements.replace(doc.id, [element("b")])


# ------------------------------------------------------------------ app_tid and sql_comment


class RecordingCursor(psycopg.Cursor[Any]):
    seen: list[str] = []  # noqa: RUF012 - shared on purpose, reset by the fixture

    def execute(self, query: Any, *args: Any, **kwargs: Any) -> Any:
        RecordingCursor.seen.append(query if isinstance(query, str) else str(query))
        return super().execute(query, *args, **kwargs)


def test_every_adapter_statement_starts_with_the_app_tid_comment(
    database_url: str, migrated_schema: str
) -> None:
    RecordingCursor.seen = []
    with ConnectionPool[Connection[Any]](
        database_url,
        kwargs={
            "autocommit": True,
            "options": f"-c search_path={migrated_schema},public",
            "cursor_factory": RecordingCursor,
        },
        min_size=1,
        max_size=2,
        open=True,
    ) as pool:
        repo, queue = PgDocumentRepository(pool), PgJobQueue(pool, 600, max_attempts=2)
        elements = PgElementRepository(pool)
        tid = new_app_tid()
        with bind_app_tid(tid):
            doc = document(created_app_tid=tid)
            repo.save(doc)
            repo.get(doc.id)
            repo.find_by_sha256(doc.sha256)
            repo.list()
            queue.enqueue(doc.id, tid)
            job = queue.claim_next()
            assert job is not None
            queue.fail(job.job_id, "x", retry=True)
            queue.complete(job.job_id)
            repo.save(doc.start_parsing().report_progress(1, 2))
            repo.update(doc.start_parsing().report_progress(2, 2))
            elements.replace(doc.id, [element("a")])
            elements.list(doc.id)
            repo.delete(doc.id)

    adapter_statements = [
        q for q in RecordingCursor.seen if any(t in q for t in ("documents", "jobs", "elements"))
    ]
    assert len(adapter_statements) >= 9
    assert any("elements" in q for q in adapter_statements)
    assert all(q.startswith(f"/* app_tid='{tid}' */ ") for q in adapter_statements)


# ------------------------------------------------------------------ the whole flow


def build_flow(pool: Pool, tmp_path: Path) -> tuple[UploadDocument, ProcessNextJob, Any, Any]:
    repo, queue = PgDocumentRepository(pool), PgJobQueue(pool, 600, max_attempts=2)
    blobs = LocalBlobStore(tmp_path / "blobs")
    telemetry = RecordingTelemetry()
    upload = UploadDocument(
        repo, blobs, queue, PdfiumInspector(), telemetry, max_bytes=10_000_000, max_pages=100
    )
    # A fake parser keeps Docling out of the database tests; the adapters are the real ones.
    parser = FakeParser(ParsedDocument(page_count=3, elements=(element("Rev. 6"),)))
    worker = ProcessNextJob(
        repo,
        queue,
        parser,
        PgElementRepository(pool),
        blobs,
        PgChunkRepository(pool),
        PgVectorIndex(pool, telemetry),
        PgKeywordIndex(pool),
        FakeEmbedder(dim=1024),
        telemetry,
        max_attempts=2,
    )
    return upload, worker, repo, telemetry


def test_upload_then_worker_makes_the_document_ready(pool: Pool, tmp_path: Path) -> None:
    upload, worker, repo, telemetry = build_flow(pool, tmp_path)
    tid = new_app_tid()
    with bind_app_tid(tid):
        result = upload.execute("sit7101.pdf", make_pdf(3))

    doc = result.document
    queued = repo.get(doc.id)
    assert queued is not None and queued.status is DocumentStatus.QUEUED
    assert rows(pool, "SELECT app_tid, status FROM jobs") == [(tid, "queued")]
    assert rows(pool, "SELECT created_app_tid FROM documents") == [(tid,)]

    assert worker.run_once() is True

    ready = repo.get(doc.id)
    assert ready is not None and ready.status is DocumentStatus.READY and ready.page_count == 3
    assert rows(pool, "SELECT status FROM jobs") == [("done",)]
    assert (tmp_path / "blobs" / blob_key(doc.id)).is_file()
    assert [lbl["outcome"] for lbl in telemetry.labels_of(kpis.UPLOADS)] == ["accepted"]
    assert [lbl["outcome"] for lbl in telemetry.labels_of(kpis.JOBS)] == ["success"]
    assert worker.run_once() is False


def test_identical_uploads_racing_yield_one_row_one_job_one_blob(
    pool: Pool, tmp_path: Path
) -> None:
    repo, queue = PgDocumentRepository(pool), PgJobQueue(pool, 600, max_attempts=2)
    blobs = LocalBlobStore(tmp_path / "blobs")
    # The fake inspector keeps pdfium out of the race, so the threads hit the database together.
    upload = UploadDocument(
        repo, blobs, queue, FakePdfInspector(), max_bytes=10_000_000, max_pages=100
    )
    data = make_pdf(1)
    threads_count = 6
    barrier = threading.Barrier(threads_count)
    ids: list[UUID] = []
    errors: list[BaseException] = []

    def go() -> None:
        try:
            barrier.wait()
            ids.append(upload.execute("a.pdf", data).document.id)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(threads_count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert errors == []
    assert len(set(ids)) == 1
    assert rows(pool, "SELECT count(*) FROM documents") == [(1,)]
    assert rows(pool, "SELECT count(*) FROM jobs") == [(1,)]
    assert len([p for p in (tmp_path / "blobs").rglob("*") if p.is_file()]) == 1


def test_delete_removes_row_jobs_and_blob(pool: Pool, tmp_path: Path) -> None:
    upload, _, repo, _ = build_flow(pool, tmp_path)
    doc = upload.execute("a.pdf", make_pdf(1)).document

    DeleteDocument(repo, LocalBlobStore(tmp_path / "blobs")).execute(doc.id)

    assert rows(pool, "SELECT count(*) FROM documents") == [(0,)]
    assert rows(pool, "SELECT count(*) FROM jobs") == [(0,)]
    assert not (tmp_path / "blobs" / blob_key(doc.id)).exists()
