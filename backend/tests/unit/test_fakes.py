"""The fakes are test infrastructure; these checks keep them honest."""

from __future__ import annotations

import io
from pathlib import Path
from uuid import uuid4

import pytest

from procurement_app.library.domain.models import Document, ElementKind, ParsedDocument
from procurement_app.qa.domain.models import ChatMessage
from procurement_app.shared.kernel import BBox
from tests.conftest import make_passage
from tests.fakes import (
    FakeBlobStore,
    FakeChatModel,
    FakeChunkRepository,
    FakeDocumentRepository,
    FakeEmbedder,
    FakeFileLocator,
    FakeImageDescriber,
    FakeJobQueue,
    FakeKeywordIndex,
    FakePageRenderer,
    FakeParser,
    FakePassageSearch,
    FakeVectorIndex,
    FakeVisionModel,
)


def test_library_fakes(new_document: Document, tmp_path: Path) -> None:
    e = FakeEmbedder(dim=4)
    assert e.embed_query("vdd") == e.embed_documents(["vdd"])[0]
    assert e.dimension == 4 and e.model_name == "fake-embedder"

    repo = FakeDocumentRepository()
    repo.save(new_document)
    assert repo.find_by_sha256(new_document.sha256) == new_document
    assert repo.list() == [new_document]
    repo.delete(new_document.id)
    assert repo.get(new_document.id) is None

    with pytest.raises(ValueError, match="differ"):
        FakeVectorIndex().upsert(uuid4(), [], [[0.0]], "m")
    vi, ki, cr = FakeVectorIndex(), FakeKeywordIndex(), FakeChunkRepository()
    vi.upsert(new_document.id, [new_document.id], [[1.0]], "m")
    vi.delete_document(new_document.id)
    ki.index(new_document.id, [])
    ki.delete_document(new_document.id)
    assert vi.search([1.0], [new_document.id], 5) == []
    assert ki.search("x", [new_document.id], 5) == []
    assert cr.get_many([uuid4()]) == []
    assert FakeImageDescriber().describe(b"", ElementKind.FIGURE, "").summary

    q = FakeJobQueue()
    d = uuid4()
    q.enqueue(d)
    assert q.claim_next() == d and q.claim_next() is None
    q.complete(d)
    assert q.done == {d: None}

    assert FakeParser(ParsedDocument(1, ())).parse(tmp_path).page_count == 1
    blobs = FakeBlobStore(root=tmp_path)
    blobs.put("k", io.BytesIO(b"%PDF-"))
    assert blobs.blobs["k"] == b"%PDF-" and blobs.path("k") == tmp_path / "k"
    blobs.delete("k")
    assert "k" not in blobs.blobs


def test_qa_and_diagram_fakes(tmp_path: Path) -> None:
    p = make_passage()
    assert FakePassageSearch([p]).search("q", [p.document_id], 5) == [p]
    assert "".join(FakeChatModel(reply="a b").stream([ChatMessage("user", "q")])) == "ab"

    d = uuid4()
    assert FakeFileLocator(tmp_path).pdf_path(d) == tmp_path / f"{d}.pdf"
    r = FakePageRenderer(words="CLK")
    box = BBox(0, 0, 1, 1)
    assert r.render_region(tmp_path, 1, box, 220).startswith(b"\x89PNG")
    assert r.words_in_region(tmp_path, 1, box) == "CLK"
    assert FakeVisionModel().ask(b"", "q", "") == "Pin 6 is CLK."
