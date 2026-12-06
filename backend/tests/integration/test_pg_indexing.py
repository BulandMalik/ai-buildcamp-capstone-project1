"""Chunk, vector and keyword adapters on real Postgres (pgvector + tsvector).

The shared VectorIndex contract runs against PgVectorIndex here, so the pgvector adapter is
held to the same rules as the in-memory fake (architecture 4.2).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from psycopg import Connection
from psycopg_pool import ConnectionPool

from procurement_app.library.adapters.outbound.pgvector.vector_index import PgVectorIndex
from procurement_app.library.adapters.outbound.postgres.chunks import PgChunkRepository
from procurement_app.library.adapters.outbound.postgres.documents import PgDocumentRepository
from procurement_app.library.adapters.outbound.postgres.keywords import PgKeywordIndex
from procurement_app.library.application.ports import DocumentGoneError
from procurement_app.library.domain.models import Chunk, Document, ElementKind
from procurement_app.shared.kernel import BBox, Provenance
from tests.vector_index_contract import axis, check_vector_index_contract

pytestmark = pytest.mark.integration

Pool = ConnectionPool[Connection[Any]]
TID = "e" * 32


def _document(document_id: UUID | None = None) -> Document:
    return Document.register(
        document_id or uuid4(),
        "sit7101.pdf",
        uuid4().hex * 2,
        datetime.now(UTC),
        created_app_tid=TID,
        page_count=16,
    )


def _chunk(document_id: UUID, ordinal: int, text: str, chunk_id: UUID | None = None) -> Chunk:
    return Chunk(
        id=chunk_id or uuid4(),
        document_id=document_id,
        ordinal=ordinal,
        kind=ElementKind.TABLE,
        text=text,
        embed_text=f"SiT7101 datasheet | {text}",
        provenance=(Provenance(3, BBox(0.1, 0.2, 0.9, 0.4)),),
        section_path=("Electrical", "Table 2"),
    )


def _saved_document(pool: Pool) -> Document:
    doc = _document()
    PgDocumentRepository(pool).save(doc)
    return doc


# ------------------------------------------------------------------ the shared contract


def test_pgvector_index_meets_the_vector_index_contract(pool: Pool) -> None:
    documents = PgDocumentRepository(pool)
    chunks = PgChunkRepository(pool)

    def register(document_id: UUID, chunk_ids: Sequence[UUID]) -> None:
        # The contract registers ids before writing vectors: the rows must exist (FKs).
        if documents.get(document_id) is None:
            documents.save(_document(document_id))
        chunks.replace(
            document_id,
            [_chunk(document_id, i, f"row {i}", cid) for i, cid in enumerate(chunk_ids)],
        )

    check_vector_index_contract(PgVectorIndex(pool), register, dim=1024)


def test_vectors_for_a_deleted_document_raise_document_gone(pool: Pool) -> None:
    index = PgVectorIndex(pool)
    with pytest.raises(DocumentGoneError):
        index.upsert(uuid4(), [uuid4()], [axis(1024, (0, 1.0))], "m")


def test_vector_length_must_match_the_column_dimension(pool: Pool) -> None:
    doc = _saved_document(pool)
    chunk = _chunk(doc.id, 0, "row")
    PgChunkRepository(pool).replace(doc.id, [chunk])
    with pytest.raises(ValueError, match="1024 dimensions"):
        PgVectorIndex(pool).upsert(doc.id, [chunk.id], [axis(8, (0, 1.0))], "m")


# ------------------------------------------------------------------ chunks


def test_chunks_round_trip_in_the_requested_order_with_provenance(pool: Pool) -> None:
    doc = _saved_document(pool)
    repo = PgChunkRepository(pool)
    first, second = _chunk(doc.id, 0, "Holdover"), _chunk(doc.id, 1, "Stability")
    repo.replace(doc.id, [first, second])
    assert repo.get_many([second.id, first.id, uuid4()]) == [second, first]
    assert repo.get_many([]) == []


def test_replacing_chunks_swaps_the_whole_set(pool: Pool) -> None:
    doc = _saved_document(pool)
    repo = PgChunkRepository(pool)
    old = _chunk(doc.id, 0, "old")
    repo.replace(doc.id, [old])
    new = _chunk(doc.id, 0, "new")
    repo.replace(doc.id, [new])
    assert repo.get_many([old.id]) == []
    assert [c.text for c in repo.get_many([new.id])] == ["new"]
    repo.delete_document(doc.id)
    assert repo.get_many([new.id]) == []


def test_chunks_for_a_deleted_document_raise_document_gone(pool: Pool) -> None:
    with pytest.raises(DocumentGoneError):
        PgChunkRepository(pool).replace(uuid4(), [_chunk(uuid4(), 0, "row")])


# ------------------------------------------------------------------ keywords


def test_keyword_search_finds_part_numbers_units_and_symbols(pool: Pool) -> None:
    doc = _saved_document(pool)
    holdover = _chunk(doc.id, 0, "Holdover stability ±50 ppm over -40 to 85 °C")
    leakage = _chunk(doc.id, 1, "Leakage 0.1 µA typical, thermal resistance RθJA 0.22 Ω")
    PgChunkRepository(pool).replace(doc.id, [holdover, leakage])
    keywords = PgKeywordIndex(pool)

    part = keywords.search("What is the SiT7101 holdover?", [doc.id], 5)
    assert part and part[0][0] == holdover.id

    assert [i for i, _ in keywords.search("µA", [doc.id], 5)] == [leakage.id]
    assert [i for i, _ in keywords.search("RθJA", [doc.id], 5)] == [leakage.id]
    assert [i for i, _ in keywords.search("Ω", [doc.id], 5)] == [leakage.id]


def test_keyword_search_ignores_other_documents_and_empty_queries(pool: Pool) -> None:
    doc = _saved_document(pool)
    other = _saved_document(pool)
    PgChunkRepository(pool).replace(doc.id, [_chunk(doc.id, 0, "Holdover stability")])
    keywords = PgKeywordIndex(pool)
    assert keywords.search("holdover", [other.id], 5) == []
    assert keywords.search("holdover", [], 5) == []
    assert keywords.search("   ", [doc.id], 5) == []
    assert keywords.search("!!! ???", [doc.id], 5) == []
    assert keywords.search("holdover", [doc.id], 0) == []


def test_keyword_hits_disappear_with_their_chunks(pool: Pool) -> None:
    doc = _saved_document(pool)
    repo = PgChunkRepository(pool)
    repo.replace(doc.id, [_chunk(doc.id, 0, "Holdover stability")])
    keywords = PgKeywordIndex(pool)
    assert keywords.search("holdover", [doc.id], 5)
    repo.delete_document(doc.id)
    assert keywords.search("holdover", [doc.id], 5) == []
