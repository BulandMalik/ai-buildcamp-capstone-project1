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
