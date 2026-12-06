"""The in-memory VectorIndex meets the same contract as every real adapter."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from procurement_app.library.application.ports import DocumentGoneError
from procurement_app.library.domain.models import Document
from tests.fakes import FakeDocumentRepository, FakeVectorIndex
from tests.vector_index_contract import axis, check_vector_index_contract


def _noop(document_id: UUID, chunk_ids: Sequence[UUID]) -> None:
    return None


def test_the_fake_meets_the_vector_index_contract() -> None:
    check_vector_index_contract(FakeVectorIndex(), _noop, dim=8)


def test_embedding_models_follow_the_stored_vectors() -> None:
    index = FakeVectorIndex()
    first, second, chunk = uuid4(), uuid4(), uuid4()
    assert index.embedding_models() == set()
    index.upsert(first, [chunk], [axis(4, (0, 1.0))], "model-a")
    index.upsert(second, [uuid4()], [axis(4, (1, 1.0))], "model-b")
    assert index.embedding_models() == {"model-a", "model-b"}
    index.upsert(first, [], [], "model-a")  # replaced by nothing: nothing left to record
    assert index.embedding_models() == {"model-b"}


def test_a_zero_vector_scores_zero_instead_of_failing() -> None:
    index, doc, chunk = FakeVectorIndex(), uuid4(), uuid4()
    index.upsert(doc, [chunk], [axis(4)], "m")
    assert index.search(axis(4, (0, 1.0)), [doc], 5) == [(chunk, 0.0)]


def test_upserting_for_a_deleted_document_raises_like_the_foreign_key() -> None:
    documents = FakeDocumentRepository()
    index = FakeVectorIndex(documents=documents)
    doc = Document.register(uuid4(), "a.pdf", "a" * 64, datetime.now(UTC))
    with pytest.raises(DocumentGoneError):
        index.upsert(doc.id, [uuid4()], [axis(4, (0, 1.0))], "m")
    documents.save(doc)
    index.upsert(doc.id, [uuid4()], [axis(4, (0, 1.0))], "m")
