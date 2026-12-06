from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from procurement_app.library.domain.models import (
    Document,
    DocumentMetadata,
    DocumentStatus,
    IllegalTransitionError,
    IndexingStep,
    ParseProgress,
)


def test_happy_path(new_document: Document) -> None:
    doc = new_document
    assert doc.status is DocumentStatus.QUEUED and not doc.is_searchable
    doc = doc.start_parsing().start_indexing(page_count=16).mark_ready()
    assert doc.status is DocumentStatus.READY
    assert doc.page_count == 16
    assert doc.is_searchable


def test_transitions_return_new_objects(new_document: Document) -> None:
    parsing = new_document.start_parsing()
    assert new_document.status is DocumentStatus.QUEUED
    assert parsing.status is DocumentStatus.PARSING


def test_failure_and_retry_clear_error(new_document: Document) -> None:
    failed = new_document.start_parsing().mark_failed("parse timeout")
    assert failed.error == "parse timeout"
    retried = failed.requeue()
    assert retried.status is DocumentStatus.QUEUED and retried.error is None


def test_ready_document_can_be_reindexed(new_document: Document) -> None:
    ready = new_document.start_parsing().start_indexing(3).mark_ready()
    assert ready.requeue().status is DocumentStatus.QUEUED


@pytest.mark.parametrize(
    "step",
    [
        lambda d: d.mark_ready(),  # queued -> ready skips parsing
        lambda d: d.start_indexing(1),  # queued -> indexing
        lambda d: d.requeue(),  # queued -> queued
        lambda d: d.start_parsing().start_parsing(),
        lambda d: d.start_parsing().start_indexing(1).mark_ready().mark_failed("x"),
    ],
)
def test_illegal_transitions_are_rejected(
    new_document: Document, step: Callable[[Document], Document]
) -> None:
    with pytest.raises(IllegalTransitionError):
        step(new_document)


@pytest.mark.parametrize(
    ("filename", "sha"),
    [("", "a" * 64), ("   ", "a" * 64), ("x.pdf", "short")],
)
def test_register_validates_input(filename: str, sha: str) -> None:
    with pytest.raises(ValueError):
        Document.register(uuid4(), filename, sha, datetime.now(UTC))


def test_failed_needs_message_and_indexing_needs_pages(new_document: Document) -> None:
    parsing = new_document.start_parsing()
    with pytest.raises(ValueError, match="error message"):
        parsing.mark_failed(" ")
    with pytest.raises(ValueError, match="page_count"):
        parsing.start_indexing(0)


def test_progress_is_reported_while_parsing_and_cleared_by_every_other_step(
    new_document: Document,
) -> None:
    parsing = new_document.start_parsing()
    assert parsing.progress is None
    halfway = parsing.report_progress(8, 16)
    assert halfway.progress == ParseProgress(8, 16) and parsing.progress is None
    assert halfway.start_indexing(16).progress is None
    assert halfway.mark_failed("x").progress is None


@pytest.mark.parametrize("done, total", [(-1, 5), (6, 5), (0, 0), (1, -1)])
def test_impossible_progress_is_rejected(done: int, total: int) -> None:
    with pytest.raises(ValueError, match="progress"):
        ParseProgress(done, total)


def test_progress_outside_parsing_is_an_illegal_transition(new_document: Document) -> None:
    with pytest.raises(IllegalTransitionError):
        new_document.report_progress(1, 2)
    with pytest.raises(IllegalTransitionError):
        new_document.start_parsing().start_indexing(2).report_progress(1, 2)


def test_metadata_is_set_when_indexing_starts_and_survives_to_ready_and_requeue(
    new_document: Document,
) -> None:
    assert new_document.metadata == DocumentMetadata()
    meta = DocumentMetadata(revision="Rev. 6", part_family="ESD5581")

    ready = new_document.start_parsing().start_indexing(3, meta).mark_ready()
    assert ready.metadata == meta
    assert ready.requeue().metadata == meta  # replaced only when the next parse finishes
    assert new_document.start_parsing().start_indexing(3).metadata == DocumentMetadata()


def test_stage_is_the_status_except_for_the_indexing_step(new_document: Document) -> None:
    assert new_document.stage == "queued"
    parsing = new_document.start_parsing()
    assert parsing.stage == "parsing"
    indexing = parsing.start_indexing(2)
    assert indexing.stage == "indexing"
    embedding = indexing.report_step(IndexingStep.EMBEDDING)
    assert embedding.stage == "embedding" and indexing.step is None
    ready = embedding.mark_ready()
    assert ready.stage == "ready" and ready.step is None


def test_step_is_only_reported_while_indexing(new_document: Document) -> None:
    with pytest.raises(IllegalTransitionError):
        new_document.report_step(IndexingStep.CHUNKING)
    with pytest.raises(IllegalTransitionError):
        new_document.start_parsing().report_step(IndexingStep.CHUNKING)
    with pytest.raises(IllegalTransitionError):
        new_document.start_parsing().start_indexing(1).mark_ready().report_step(
            IndexingStep.STORING
        )


def test_failure_records_the_stage_it_happened_in(new_document: Document) -> None:
    parsing = new_document.start_parsing()
    assert parsing.mark_failed("x").failed_stage == "parsing"
    embedding = parsing.start_indexing(2).report_step(IndexingStep.EMBEDDING)
    failed = embedding.mark_failed("x")
    assert failed.failed_stage == "embedding" and failed.step is None
    assert failed.stage == "failed"
    assert new_document.mark_failed("x").failed_stage == "queued"


def test_requeue_and_restart_clear_step_and_failed_stage(new_document: Document) -> None:
    failed = (
        new_document.start_parsing()
        .start_indexing(2)
        .report_step(IndexingStep.STORING)
        .mark_failed("x")
    )
    requeued = failed.requeue()
    assert requeued.failed_stage is None and requeued.step is None
    assert failed.requeue().start_parsing().failed_stage is None
