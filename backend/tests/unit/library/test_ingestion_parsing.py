"""Phase 2: what the worker does with the parser (progress, results, timeouts, deletion)."""

from __future__ import annotations

import time

import pytest

from procurement_app.library.application.ingestion import (
    INTERNAL_ERROR,
    PARSE_FAILED,
    ProcessNextJob,
    user_message,
)
from procurement_app.library.application.ports import ParseFailedError, ParseTimeoutError
from procurement_app.library.domain.models import (
    Document,
    DocumentStatus,
    Element,
    ElementKind,
    ParsedDocument,
    TableData,
)
from procurement_app.library.domain.parsing import extract_metadata, strip_nul
from procurement_app.shared import kpis
from procurement_app.shared.kernel import BBox, ContentSource, Provenance
from tests.fakes import FakeDocumentRepository
from tests.unit.library.test_ingestion import TID, Env


def el(
    kind: ElementKind,
    text: str,
    page: int = 1,
    box: tuple[float, float, float, float] = (0.1, 0.3, 0.9, 0.4),
    source: ContentSource = ContentSource.TEXT_LAYER,
) -> Element:
    return Element(kind, text, (Provenance(page, BBox(*box)),), source=source)


class StatusRecordingRepo(FakeDocumentRepository):
    """Remembers every status saved, every parse-progress update and every indexing step."""

    def __init__(self) -> None:
        super().__init__()
        self.saved: list[DocumentStatus] = []
        self.updates: list[tuple[DocumentStatus, tuple[int, int] | None]] = []
        self.steps: list[str] = []
        self.tids: list[str | None] = []

    def save(self, document: Document) -> None:
        self.saved.append(document.status)
        super().save(document)

    def update(self, document: Document) -> bool:
        from procurement_app.shared.telemetry import current_app_tid

        if document.step is not None:
            self.steps.append(document.step.value)
        if document.status is not DocumentStatus.PARSING:
            return super().update(document)
        progress = document.progress
        self.updates.append(
            (document.status, (progress.pages_done, progress.pages_total) if progress else None)
        )
        self.tids.append(current_app_tid())
        return super().update(document)


def test_parsed_elements_and_metadata_are_stored_and_the_walk_is_in_order() -> None:
    repo = StatusRecordingRepo()
    env = Env(repo)
    env.parser.result = ParsedDocument(
        page_count=3,
        elements=(
            el(ElementKind.HEADING, "ESD5581 ESD Protection Diode"),
            el(ElementKind.TEXT, "Rev. 6", page=1, box=(0.1, 0.95, 0.3, 0.99)),
            el(ElementKind.TEXT, "visit onsemi.com", page=2),
        ),
    )
    env.parser.progress = [(1, 3), (3, 3)]
    doc = env.add(page_count=3)

    env.worker.run_once()

    ready = env.repo.get(doc.id)
    assert ready is not None and ready.status is DocumentStatus.READY
    assert ready.page_count == 3
    assert ready.metadata.revision == "Rev. 6"
    assert ready.metadata.part_family == "ESD5581"
    assert ready.metadata.manufacturer == "onsemi"
    assert ready.progress is None  # only meaningful while parsing
    stored = env.elements.list(doc.id)
    assert [s.element.text for s in stored] == [
        "ESD5581 ESD Protection Diode",
        "Rev. 6",
        "visit onsemi.com",
    ]
    # queued -> parsing -> indexing -> ready, one save each (progress goes through update)
    assert repo.saved[-3:] == [
        DocumentStatus.PARSING,
        DocumentStatus.INDEXING,
        DocumentStatus.READY,
    ]
    assert env.parser.paths == [env.blobs.path(f"documents/{doc.id}.pdf")]


def test_progress_is_saved_while_parsing_with_the_job_tid() -> None:
    repo = StatusRecordingRepo()
    env = Env(repo)
    env.parser.progress = [(0, 5), (2, 5), (5, 5)]
    env.add()

    env.worker.run_once()

    assert repo.updates == [(DocumentStatus.PARSING, p) for p in [(0, 5), (2, 5), (5, 5)]]
    assert repo.tids == [TID] * 3


def test_odd_progress_numbers_from_a_parser_are_clamped_not_fatal() -> None:
    repo = StatusRecordingRepo()
    env = Env(repo)
    env.parser.progress = [(9, 5), (-1, 0)]
    env.add()

    env.worker.run_once()

    assert [u[1] for u in repo.updates] == [(5, 5), (0, 1)]
    final = env.repo.get(env.queue.jobs[0].document_id)
    assert final is not None and final.status is DocumentStatus.READY


def test_the_parser_page_count_wins_over_the_upload_count() -> None:
    env = Env()
    env.parser.result = ParsedDocument(page_count=7, elements=())
    doc = env.add(page_count=5)

    env.worker.run_once()

    ready = env.repo.get(doc.id)
    assert ready is not None and ready.page_count == 7 and ready.status is DocumentStatus.READY


def test_a_pdf_without_text_is_ready_with_zero_elements_not_failed() -> None:
    env = Env()
    env.parser.result = ParsedDocument(page_count=2, elements=(), pages_without_text_layer=(1, 2))
    doc = env.add()

    env.worker.run_once()

    ready = env.repo.get(doc.id)
    assert ready is not None and ready.status is DocumentStatus.READY
    assert env.elements.list(doc.id) == []
    assert env.outcomes() == [{"kind": "ingest", "outcome": "success"}]


def test_cleaning_runs_before_storing() -> None:
    env = Env()
    env.parser.result = ParsedDocument(
        page_count=2,
        elements=(
            el(ElementKind.PAGE_FURNITURE, "Legal footer", page=1, box=(0.1, 0.95, 0.9, 0.99)),
            el(ElementKind.TEXT, "Body text", page=1),
            el(ElementKind.TEXT, "from the future", page=9),  # page outside 1..2
        ),
    )
    doc = env.add()

    env.worker.run_once()

    assert [s.element.text for s in env.elements.list(doc.id)] == ["Body text"]


def test_parse_kpis_pages_and_elements_are_recorded_without_ids() -> None:
    env = Env()
    env.parser.result = ParsedDocument(
        page_count=3,
        elements=(
            el(ElementKind.TEXT, "digital", page=1),
            el(ElementKind.TEXT, "scanned words", page=2, source=ContentSource.OCR),
            el(ElementKind.TABLE, "| a |", page=1, box=(0.1, 0.5, 0.9, 0.7)),
        ),
    )
    doc = env.add(page_count=3)

    env.worker.run_once()

    t = env.telemetry
    stages = ["parse", "chunk", "embed", "index"]
    assert t.labels_of(kpis.INGEST_STAGE_RUNS) == [
        {"stage": stage, "outcome": "success"} for stage in stages
    ]
    assert t.labels_of(kpis.INGEST_STAGE_DURATION) == [{"stage": stage} for stage in stages]
    pages = {m["ocr"]: v for n, v, m in t.records if n == kpis.INGEST_PAGES.name}
    assert pages == {"true": 1, "false": 2}
    counted = {
        (m["kind"], m["source"]): v for n, v, m in t.records if n == kpis.INGEST_ELEMENTS.name
    }
    assert counted == {("text", "text_layer"): 1, ("text", "ocr"): 1, ("table", "text_layer"): 1}
    labels = [v for _, _, m in t.records for v in m.values()]
    assert str(doc.id) not in labels and TID not in labels


@pytest.mark.parametrize(
    ("error", "message", "error_type"),
    [
        (
            ParseTimeoutError(1200),
            "parsing took longer than 20 minutes and was stopped",
            "ParseTimeoutError",
        ),
        (ParseFailedError("exit status -9"), PARSE_FAILED, "ParseFailedError"),
    ],
    ids=["timeout", "crash"],
)
def test_timeouts_and_crashes_fail_the_document_at_once_and_are_not_retried(
    error: Exception, message: str, error_type: str
) -> None:
    env = Env(max_attempts=3)
    env.parser.error = error
    doc = env.add()

    assert env.worker.run_once() is True

    failed = env.repo.get(doc.id)
    assert failed is not None and failed.status is DocumentStatus.FAILED
    assert failed.error == message
    job = env.queue.of(doc.id)[0]
    assert job.status == "failed" and job.attempts == 1  # final on the first attempt
    assert env.worker.run_once() is False
    assert env.telemetry.labels_of(kpis.INGEST_STAGE_RUNS) == [
        {"stage": "parse", "outcome": "failure", "error_type": error_type}
    ]
    assert env.outcomes() == [{"kind": "ingest", "outcome": "failure", "error_type": error_type}]
    assert env.elements.list(doc.id) == []


def test_other_parser_errors_still_use_the_retry_budget() -> None:
    env = Env(max_attempts=2)
    env.parser.error = RuntimeError("model file locked")
    doc = env.add()

    env.worker.run_once()
    after_first = env.repo.get(doc.id)
    assert after_first is not None and after_first.status is DocumentStatus.QUEUED

    env.worker.run_once()
    final = env.repo.get(doc.id)
    assert final is not None and final.status is DocumentStatus.FAILED
    assert final.error == INTERNAL_ERROR


@pytest.mark.parametrize(("seconds", "minutes"), [(1200, 20), (90, 2), (60, 1), (1, 1)], ids=str)
def test_the_timeout_message_names_whole_minutes(seconds: int, minutes: int) -> None:
    unit = "minute" if minutes == 1 else "minutes"
    assert user_message(ParseTimeoutError(seconds)) == (
        f"parsing took longer than {minutes} {unit} and was stopped"
    )


def test_document_deleted_while_parsing_stops_the_parse_and_completes_the_job() -> None:
    reports: list[int] = []

    class DeletedMidParse(FakeDocumentRepository):
        def update(self, document: Document) -> bool:
            reports.append(document.progress.pages_done if document.progress else -1)
            self.docs.pop(document.id, None)  # the user deletes the document right then
            return super().update(document)  # now False: the row is gone

    env = Env(DeletedMidParse())
    env.parser.progress = [(1, 5), (2, 5)]
    doc = env.add()

    assert env.worker.run_once() is True

    assert reports == [1]  # the failed progress save stopped the parser
    assert env.repo.get(doc.id) is None  # never re-created by a progress save
    assert env.queue.of(doc.id)[0].status == "done"
    assert env.outcomes() == []
    assert env.telemetry.labels_of(kpis.INGEST_STAGE_RUNS) == [
        {"stage": "parse", "outcome": "cancelled"}
    ]
    assert env.elements.rows == {}


def test_document_deleted_before_the_elements_are_stored_completes_the_job() -> None:
    env = Env()
    doc = env.add()
    env.parser.before_finish = lambda: env.repo.delete(doc.id)

    env.worker.run_once()

    assert env.repo.get(doc.id) is None
    assert env.queue.of(doc.id)[0].status == "done"
    assert env.outcomes() == []


def test_requeue_of_a_ready_document_replaces_its_elements() -> None:
    env = Env()
    env.parser.result = ParsedDocument(2, (el(ElementKind.TEXT, "first"),))
    doc = env.add()
    env.worker.run_once()
    env.parser.result = ParsedDocument(2, (el(ElementKind.TEXT, "second"),))
    env.queue.enqueue(doc.id, TID)

    env.worker.run_once()

    assert [s.element.text for s in env.elements.list(doc.id)] == ["second"]


# The worker runs these steps after the parser's time limit, so a hostile PDF must not be
# able to make them slow. Budget: under 1 s on a laptop; 2 s leaves room for a slow CI runner.
CLEANUP_BUDGET_S = 2.0


def test_cleanup_and_metadata_stay_fast_on_a_hostile_parse_result() -> None:
    pages = 100_000
    grid = TableData((("Parameter", "Value"),), (("VF", "0.7"),))
    elements = [
        el(ElementKind.HEADING, "A" + "1" * 999_998 + "a"),  # 1,000,000 characters
        el(ElementKind.HEADING, "ESD5581 Low Capacitance ESD Protection"),
        el(ElementKind.TEXT, "Document No" + " " * 99_000 + "x"),
    ]
    for page in range(1, pages + 1):  # one table continued over every page, text in between
        elements.append(
            Element(
                ElementKind.TABLE,
                grid.to_markdown(),
                (Provenance(page, BBox(0.1, 0.3, 0.9, 0.4)),),
                label="Table 1",
                table=grid,
            )
        )
        elements.append(el(ElementKind.TEXT, "body", page))
    elements = elements[:200_000]
    parsed = ParsedDocument(pages, tuple(elements))

    started = time.perf_counter()
    metadata = extract_metadata(strip_nul(list(parsed.elements)))
    cleaned = ProcessNextJob._clean(parsed)
    elapsed = time.perf_counter() - started

    assert len(parsed.elements) == 200_000
    assert elapsed < CLEANUP_BUDGET_S, f"cleanup took {elapsed:.2f} s"
    assert metadata.part_family == "ESD5581"
    [merged] = [e for e in cleaned if e.kind is ElementKind.TABLE]
    assert merged.table is not None and len(merged.table.rows) == len(merged.provenance)
    assert len(merged.provenance) == (200_000 - 3 + 1) // 2
