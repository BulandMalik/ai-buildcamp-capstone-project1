"""The shared `VectorIndex` contract (docs/architecture.md 4.2). Every adapter runs it.

`check_vector_index_contract(index, register)` holds the rules, so the in-memory fake, the
pgvector adapter and later Milvus are held to the same behaviour. `register(document_id,
chunk_ids)` makes the ids valid for the store under test (the Postgres adapter needs the
document and chunk rows to exist); the fake needs nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from uuid import UUID, uuid4

import pytest

from procurement_app.library.application.ports import VectorIndex

Register = Callable[[UUID, Sequence[UUID]], None]
MODEL = "contract-model"


def axis(dim: int, *hot: tuple[int, float]) -> list[float]:
    """A vector that is zero except at the given `(position, value)` pairs."""
    vector = [0.0] * dim
    for position, value in hot:
        vector[position] = value
    return vector


def check_vector_index_contract(index: VectorIndex, register: Register, dim: int = 1024) -> None:
    doc_a, doc_b = uuid4(), uuid4()
    a1, a2, b1 = uuid4(), uuid4(), uuid4()
    register(doc_a, [a1, a2])
    register(doc_b, [b1])
    index.upsert(doc_a, [a1, a2], [axis(dim, (0, 1.0)), axis(dim, (1, 1.0))], MODEL)
    index.upsert(doc_b, [b1], [axis(dim, (0, 1.0))], MODEL)

    # 1. search only returns ids of the given documents
    hits = index.search(axis(dim, (0, 1.0)), [doc_a], 10)
    assert {i for i, _ in hits} <= {a1, a2} and a1 in {i for i, _ in hits}
    assert b1 not in {i for i, _ in index.search(axis(dim, (0, 1.0)), [doc_a], 10)}
    both = index.search(axis(dim, (0, 1.0)), [doc_a, doc_b], 10)
    assert {i for i, _ in both} == {a1, a2, b1}
    assert index.search(axis(dim, (0, 1.0)), [], 10) == []
    assert index.search(axis(dim, (0, 1.0)), [uuid4()], 10) == []

    # 2. a vector finds itself first, and results are best first, highest score first
    for chunk_id, vector in ((a1, axis(dim, (0, 1.0))), (a2, axis(dim, (1, 1.0)))):
        top_id, top_score = index.search(vector, [doc_a], 10)[0]
        assert top_id == chunk_id and top_score == pytest.approx(1.0, abs=1e-4)
    ranked = index.search(axis(dim, (0, 1.0), (1, 0.5)), [doc_a], 10)
    assert [i for i, _ in ranked] == [a1, a2]
    assert ranked[0][1] > ranked[1][1]

    # limit is respected
    assert len(index.search(axis(dim, (0, 1.0)), [doc_a, doc_b], 2)) == 2
    assert index.search(axis(dim, (0, 1.0)), [doc_a], 0) == []

    # 3. a mismatch between ids and vectors is an error and changes nothing
    with pytest.raises(ValueError, match="differ"):
        index.upsert(doc_a, [a1, a2], [axis(dim, (0, 1.0))], MODEL)
    assert {i for i, _ in index.search(axis(dim, (0, 1.0)), [doc_a], 10)} == {a1, a2}

    # 4. upserting a document again replaces its vectors (idempotent)
    index.upsert(doc_a, [a1, a2], [axis(dim, (0, 1.0)), axis(dim, (1, 1.0))], MODEL)
    assert sorted(i for i, _ in index.search(axis(dim, (0, 1.0)), [doc_a], 10)) == sorted([a1, a2])
    a3 = uuid4()
    register(doc_a, [a3])
    index.upsert(doc_a, [a3], [axis(dim, (2, 1.0))], MODEL)
    assert {i for i, _ in index.search(axis(dim, (0, 1.0)), [doc_a], 10)} == {a3}
    assert {i for i, _ in index.search(axis(dim, (0, 1.0)), [doc_b], 10)} == {b1}

    # 5. the embedding model is recorded
    assert MODEL in index.embedding_models()

    # 6. delete_document removes every vector of that document and only that document
    index.delete_document(doc_a)
    assert index.search(axis(dim, (2, 1.0)), [doc_a], 10) == []
    assert {i for i, _ in index.search(axis(dim, (0, 1.0)), [doc_b], 10)} == {b1}
    index.delete_document(doc_a)  # deleting twice is fine
    index.delete_document(doc_b)
    assert index.search(axis(dim, (0, 1.0)), [doc_a, doc_b], 10) == []
