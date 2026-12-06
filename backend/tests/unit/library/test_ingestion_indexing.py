"""Phase 3: the worker chunks, embeds and indexes a parsed document before it is `ready`."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from uuid import UUID

import pytest

from procurement_app.library.application.embedding_check import CheckEmbeddingModel
from procurement_app.library.application.ingestion import INTERNAL_ERROR, ProcessNextJob
from procurement_app.library.application.published import SearchPassages
from procurement_app.library.domain.models import (
    Document,
    DocumentStatus,
    Element,
    ElementKind,
    ParsedDocument,
    TableData,
)
from procurement_app.shared import kpis
from procurement_app.shared.kernel import BBox, Provenance
from tests.fakes import FakeEmbedder, FakeVectorIndex
from tests.unit.library.test_ingestion import Env

STAGES = ["parse", "chunk", "embed", "index"]


def el(
    kind: ElementKind, text: str, *, section: tuple[str, ...] = ("Intro",), **kw: object
) -> Element:
    return Element(
        kind,
        text,
        (Provenance(1, BBox(0.1, 0.2, 0.9, 0.3)),),
        section,
        **kw,  # type: ignore[arg-type]
    )


def grid() -> Element:
    table = TableData(
        (("Parameter", "Min", "Max"),),
        (("Holdover", "Holdover", "Holdover"), ("Aging", "1", "3")),
    )
    return el(ElementKind.TABLE, table.to_markdown(), label="Table 2", table=table)


def env_with(*elements: Element, pages: int = 2) -> tuple[Env, Document]:
    env = Env()
    env.parser.result = ParsedDocument(page_count=pages, elements=tuple(elements))
    return env, env.add(page_count=pages)


def test_a_ready_document_has_chunks_vectors_and_keyword_tokens() -> None:
    env, doc = env_with(
        el(ElementKind.HEADING, "Features"),
        el(ElementKind.TEXT, "Supply voltage Vdd is 1.8 V.", section=("Features",)),
        grid(),
    )

    env.worker.run_once()

    ready = env.repo.get(doc.id)
    assert ready is not None and ready.status is DocumentStatus.READY
    stored = sorted(env.chunks.chunks.values(), key=lambda c: c.ordinal)
    assert [c.kind for c in stored] == [ElementKind.TEXT, ElementKind.TABLE]
    assert all(c.embed_text.startswith("a.pdf | ") for c in stored)  # filename: no part family
    assert env.embedder.calls == len(stored)
    assert set(env.vectors.rows) == {c.id for c in stored}
    assert env.vectors.embedding_models() == {"fake-embedder"}
    assert env.keywords.docs[doc.id] == stored


def test_chunk_titles_use_the_part_family_when_the_parser_found_one() -> None:
    env, _ = env_with(
        el(ElementKind.HEADING, "ESD5581 ESD Protection Diode", section=()),
        el(ElementKind.TEXT, "Low clamping voltage.", section=("Features",)),
    )
    env.worker.run_once()
    chunk = next(iter(env.chunks.chunks.values()))
    assert chunk.embed_text.startswith("ESD5581 | Features\n")


def test_the_configured_chunk_sizes_are_used() -> None:
    env, _ = env_with(*(el(ElementKind.TEXT, f"Sentence number {i:03d} here.") for i in range(40)))
    env.worker = ProcessNextJob(
        env.repo,
        env.queue,
        env.parser,
        env.elements,
        env.blobs,
        env.chunks,
        env.vectors,
        env.keywords,
        env.embedder,
        env.telemetry,
        max_attempts=2,
        chunk_max_chars=200,
        chunk_overlap_chars=0,
    )
    env.worker.run_once()
    chunks = list(env.chunks.chunks.values())
    assert len(chunks) > 3 and all(len(c.embed_text) <= 200 for c in chunks)


def test_the_stage_kpis_cover_chunk_embed_and_index() -> None:
    env, _ = env_with(el(ElementKind.TEXT, "Vdd is 1.8 V."))
    env.worker.run_once()
    assert env.telemetry.labels_of(kpis.INGEST_STAGE_RUNS) == [
        {"stage": s, "outcome": "success"} for s in STAGES
    ]
    assert env.telemetry.labels_of(kpis.INGEST_STAGE_DURATION) == [{"stage": s} for s in STAGES]


def test_indexing_the_same_document_again_replaces_instead_of_adding() -> None:
    env, doc = env_with(el(ElementKind.TEXT, "Vdd is 1.8 V."), grid())
    env.worker.run_once()
    first = set(env.chunks.chunks)

    ready = env.repo.get(doc.id)
    assert ready is not None
    env.repo.save(ready.requeue())
    env.queue.enqueue(doc.id, "e" * 32)
    env.worker.run_once()

    assert len(env.chunks.chunks) == len(first) and set(env.chunks.chunks).isdisjoint(first)
    assert set(env.vectors.rows) == set(env.chunks.chunks)
    assert len(env.keywords.docs[doc.id]) == len(first)


def test_a_document_without_elements_clears_old_data_and_skips_the_embedder() -> None:
    env, doc = env_with(el(ElementKind.TEXT, "Vdd is 1.8 V."))
    env.worker.run_once()
    assert env.chunks.chunks

    env.parser.result = ParsedDocument(page_count=2, elements=())
    ready = env.repo.get(doc.id)
    assert ready is not None
    env.repo.save(ready.requeue())
    env.queue.enqueue(doc.id, "e" * 32)
    calls = env.embedder.calls
    env.worker.run_once()

    assert env.repo.get(doc.id).status is DocumentStatus.READY  # type: ignore[union-attr]
    assert env.chunks.chunks == {} and env.vectors.rows == {}
    assert env.embedder.calls == calls and env.keywords.docs[doc.id] == []


def test_search_finds_the_document_only_once_it_is_ready() -> None:
    env, doc = env_with(
        el(ElementKind.TEXT, "Supply voltage Vdd is 1.8 V."), el(ElementKind.TEXT, "Other text.")
    )
    search = SearchPassages(
        env.embedder, env.vectors, env.keywords, env.chunks, env.repo, candidates=10
    )
    assert search.search("supply voltage", [doc.id], 5) == []  # queued: not searchable

    env.worker.run_once()

    hits = search.search("supply voltage", [doc.id], 5)
    assert hits and "Supply voltage" in hits[0].text
    assert hits[0].provenance[0].page == 1 and hits[0].section_path == ("Intro",)


def test_the_document_is_not_ready_while_its_vectors_are_written() -> None:
    statuses: list[DocumentStatus] = []

    class Watching(FakeVectorIndex):
        def upsert(
            self,
            document_id: UUID,
            chunk_ids: Sequence[UUID],
            vectors: Sequence[Sequence[float]],
            embedding_model: str,
        ) -> None:
            current = env.repo.get(document_id)
            assert current is not None
            statuses.append(current.status)
            super().upsert(document_id, chunk_ids, vectors, embedding_model)

    env, doc = env_with(el(ElementKind.TEXT, "Vdd is 1.8 V."))
    env.vectors = Watching(env.repo)
    env.worker = ProcessNextJob(
        env.repo,
        env.queue,
        env.parser,
        env.elements,
        env.blobs,
        env.chunks,
        env.vectors,
        env.keywords,
        env.embedder,
        env.telemetry,
        max_attempts=2,
    )
    env.worker.run_once()
    assert statuses == [DocumentStatus.INDEXING]
    assert env.repo.get(doc.id).status is DocumentStatus.READY  # type: ignore[union-attr]


class BrokenEmbedder(FakeEmbedder):
    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        raise ModelDownError("the endpoint is down")


class ModelDownError(RuntimeError):  # not an OSError: a model failure, not storage
    pass


def test_an_embedding_failure_fails_the_document_and_stores_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    env, doc = env_with(el(ElementKind.TEXT, "Vdd is 1.8 V."))
    env.embedder = BrokenEmbedder()
    env.worker = ProcessNextJob(
        env.repo,
        env.queue,
        env.parser,
        env.elements,
        env.blobs,
        env.chunks,
        env.vectors,
        env.keywords,
        env.embedder,
        env.telemetry,
        max_attempts=1,
    )
    with caplog.at_level(logging.ERROR):
        env.worker.run_once()

    failed = env.repo.get(doc.id)
    assert failed is not None and failed.status is DocumentStatus.FAILED
    assert failed.error == INTERNAL_ERROR
    assert env.chunks.chunks == {} and env.vectors.rows == {} and env.keywords.docs == {}
    stage = env.telemetry.labels_of(kpis.INGEST_STAGE_RUNS)
    assert stage[-1] == {"stage": "embed", "outcome": "failure", "error_type": "ModelDownError"}
    assert "the endpoint is down" in env.queue.of(doc.id)[0].last_error  # type: ignore[operator]


def test_a_document_deleted_while_it_is_indexed_completes_the_job_without_a_trace() -> None:
    env, doc = env_with(el(ElementKind.TEXT, "Vdd is 1.8 V."))
    original = env.embedder.embed_documents

    def delete_then_embed(texts: Sequence[str]) -> list[list[float]]:
        env.repo.delete(doc.id)  # the user deletes it between embedding and storing
        return original(texts)

    env.embedder.embed_documents = delete_then_embed  # type: ignore[method-assign]
    env.worker.run_once()

    assert env.repo.get(doc.id) is None
    assert env.queue.of(doc.id)[0].status == "done"
    assert env.chunks.chunks == {} and env.vectors.rows == {}
    assert env.telemetry.labels_of(kpis.INGEST_STAGE_RUNS)[-1] == {
        "stage": "index",
        "outcome": "cancelled",
    }
    assert env.outcomes() == []


# ---------------------------------------------------------------- startup check


def test_the_embedding_check_reports_and_logs_a_model_mismatch(
    caplog: pytest.LogCaptureFixture,
) -> None:
    vectors, embedder = FakeVectorIndex(), FakeEmbedder()
    check = CheckEmbeddingModel(vectors, embedder)
    assert check.execute() == set()  # nothing stored yet

    doc, chunk = UUID(int=1), UUID(int=2)
    vectors.upsert(doc, [chunk], [[1.0] * 8], embedder.model_name)
    assert check.execute() == set()

    vectors.upsert(UUID(int=3), [UUID(int=4)], [[1.0] * 8], "old-model")
    with caplog.at_level(logging.ERROR):
        assert check.execute() == {"old-model"}
    assert "old-model" in caplog.text and embedder.model_name in caplog.text
    assert [r.levelno for r in caplog.records] == [logging.ERROR]
