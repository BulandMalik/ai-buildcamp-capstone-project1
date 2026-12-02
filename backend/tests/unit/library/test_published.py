from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from procurement_app.library.application.published import (
    DocumentFiles,
    DocumentNotFoundError,
    DocumentNotReadyError,
    SearchPassages,
    blob_key,
)
from procurement_app.library.domain.models import Chunk, Document, ElementKind
from procurement_app.shared.kernel import BBox, ContentSource, Provenance
from tests.fakes import (
    FakeBlobStore,
    FakeChunkRepository,
    FakeDocumentRepository,
    FakeEmbedder,
    FakeKeywordIndex,
    FakeVectorIndex,
)


def _chunk(doc: Document, text: str, source: ContentSource = ContentSource.TEXT_LAYER) -> Chunk:
    return Chunk(
        uuid4(),
        doc.id,
        0,
        ElementKind.TABLE,
        text,
        text,
        (Provenance(5, BBox(0, 0, 1, 1)),),
        source=source,
    )


def _search_over(doc: Document, *chunks: Chunk) -> tuple[SearchPassages, FakeEmbedder]:
    emb = FakeEmbedder()
    repo, store = FakeDocumentRepository(), FakeChunkRepository()
    vectors, keywords = FakeVectorIndex(), FakeKeywordIndex()
    store.replace(doc.id, chunks)
    vectors.upsert(
        doc.id, [c.id for c in chunks], emb.embed_documents([c.embed_text for c in chunks]), "m"
    )
    keywords.index(doc.id, chunks)
    repo.save(doc)
    emb.calls = 0
    return SearchPassages(emb, vectors, keywords, store, repo, candidates=10), emb


def test_search_skips_documents_that_are_not_ready(new_document: Document) -> None:
    search, emb = _search_over(new_document, _chunk(new_document, "vdd 3.47 v"))
    assert search.search("vdd", [new_document.id], 5) == []
    assert emb.calls == 0  # no embedding work for nothing


def test_hybrid_search_fuses_and_hydrates(new_document: Document) -> None:
    ready = new_document.start_parsing().start_indexing(16).mark_ready()
    exact = _chunk(ready, "supply voltage vdd 3.47 v")
    figure = _chunk(ready, "pinout clk pin 6", ContentSource.VISION_MODEL)
    search, _ = _search_over(ready, exact, figure)

    hits = search.search("supply voltage vdd", [ready.id, uuid4()], 5)
    assert hits[0].text == "supply voltage vdd 3.47 v"  # ranked by both retrievers
    assert {h.text for h in hits} == {exact.text, figure.text}  # dense finds the other
    assert all(h.score > 0 for h in hits)
    assert next(h for h in hits if h.text == figure.text).is_approximate
    assert search.search("   ", [ready.id], 5) == []


def test_document_files(new_document: Document, tmp_path: Path) -> None:
    repo = FakeDocumentRepository()
    files = DocumentFiles(repo, FakeBlobStore(root=tmp_path))
    with pytest.raises(DocumentNotFoundError):
        files.pdf_path(new_document.id)
    repo.save(new_document)
    with pytest.raises(DocumentNotReadyError):
        files.pdf_path(new_document.id)
    repo.save(new_document.start_parsing().start_indexing(1).mark_ready())
    assert files.pdf_path(new_document.id) == tmp_path / blob_key(new_document.id)


def test_search_records_hit_and_empty_kpis(new_document: Document) -> None:
    from dataclasses import replace

    from procurement_app.shared import kpis
    from tests.fakes import RecordingTelemetry

    ready = new_document.start_parsing().start_indexing(16).mark_ready()
    search, _ = _search_over(ready, _chunk(ready, "supply voltage vdd 3.47 v"))
    t = RecordingTelemetry()
    search = replace(search, telemetry=t)
    search.search("vdd", [ready.id], 5)
    search.search("vdd", [uuid4()], 5)
    assert t.labels_of(kpis.SEARCHES) == [{"outcome": "hit"}, {"outcome": "empty"}]
    assert len(t.labels_of(kpis.SEARCH_DURATION)) == 2
