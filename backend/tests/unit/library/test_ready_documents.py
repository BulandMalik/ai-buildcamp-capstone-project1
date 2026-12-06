"""The Library's published catalog view for the assistant: ready documents only."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from procurement_app.library.application.published import ListReadyDocuments
from procurement_app.library.domain.models import Document, DocumentMetadata
from tests.fakes import FakeDocumentRepository


def _ready(
    documents: FakeDocumentRepository,
    filename: str,
    pages: int = 16,
    metadata: DocumentMetadata | None = None,
) -> Document:
    doc = Document.register(uuid4(), filename, uuid4().hex * 2, datetime.now(UTC))
    doc = doc.start_parsing().start_indexing(pages, metadata or DocumentMetadata()).mark_ready()
    documents.save(doc)
    return doc


def test_lists_title_revision_and_pages_of_ready_documents_in_the_order_asked() -> None:
    repo = FakeDocumentRepository()
    esd = _ready(
        repo,
        "esd5581-rev6.pdf",
        pages=5,
        metadata=DocumentMetadata(part_family="ESD5581", revision="Rev. 6"),
    )
    sit = _ready(repo, "sit7101.pdf", pages=16)

    found = ListReadyDocuments(repo).execute([sit.id, esd.id])

    assert [(d.document_id, d.title, d.revision, d.page_count) for d in found] == [
        (sit.id, "sit7101.pdf", None, 16),
        (esd.id, "ESD5581", "Rev. 6", 5),
    ]


def test_documents_that_are_not_ready_unknown_or_unindexed_are_skipped() -> None:
    repo = FakeDocumentRepository()
    ready = _ready(repo, "pds3200.pdf", pages=5)
    queued = Document.register(uuid4(), "queued.pdf", "a" * 64, datetime.now(UTC))
    repo.save(queued)
    failed = queued.start_parsing().mark_failed("boom")
    repo.save(failed)

    found = ListReadyDocuments(repo).execute([queued.id, failed.id, uuid4(), ready.id])

    assert [d.document_id for d in found] == [ready.id]


def test_an_empty_selection_gives_an_empty_list() -> None:
    assert ListReadyDocuments(FakeDocumentRepository()).execute([]) == []
