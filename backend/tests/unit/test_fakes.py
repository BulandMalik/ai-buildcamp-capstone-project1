"""The fakes are test infrastructure; these checks keep them honest."""

from __future__ import annotations

import io
from pathlib import Path
from uuid import uuid4

import pytest

from procurement_app.library.application.ports import DocumentGoneError
from procurement_app.library.domain.models import (
    Document,
    Element,
    ElementKind,
    ParsedDocument,
)
from procurement_app.qa.domain.models import ChatMessage
from procurement_app.shared.kernel import BBox, Provenance
from tests.conftest import make_passage
from tests.fakes import (
    FakeBlobStore,
    FakeChatModel,
    FakeChunkRepository,
    FakeDocumentRepository,
    FakeElementRepository,
    FakeEmbedder,
    FakeFileLocator,
    FakeImageDescriber,
    FakeJobQueue,
    FakeKeywordIndex,
    FakePageRenderer,
    FakeParser,
    FakePassageSearch,
    FakePdfInspector,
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
    q.enqueue(d, "a" * 32)
    job = q.claim_next()
    assert job is not None and job.document_id == d and job.app_tid == "a" * 32
    assert job.attempts == 1 and q.claim_next() is None
    q.fail(job.job_id, "boom", retry=True)
    again = q.claim_next()
    assert again is not None and again.attempts == 2 and again.job_id == job.job_id
    q.fail(again.job_id, "boom", retry=False)
    assert q.claim_next() is None and q.of(d)[0].status == "failed"
    q.enqueue(uuid4(), "b" * 32)
    second = q.claim_next()
    assert second is not None
    q.complete(second.job_id)
    assert q.jobs[-1].status == "done"

    crashed = FakeJobQueue(max_attempts=2)
    crashed.enqueue(d, "c" * 32)
    assert crashed.claim_next() is not None
    crashed.jobs[0].stale = True  # its worker died
    assert crashed.fail_abandoned("stopped") == []  # one attempt left
    reclaimed = crashed.claim_next()
    assert reclaimed is not None and reclaimed.attempts == 2
    crashed.jobs[0].stale = True
    assert crashed.claim_next() is None
    [given_up] = crashed.fail_abandoned("stopped")
    assert given_up == reclaimed and crashed.jobs[0].status == "failed"
    assert crashed.jobs[0].last_error == "stopped" and crashed.fail_abandoned("x") == []

    inspector = FakePdfInspector(error=ValueError("bad"))
    with pytest.raises(ValueError, match="bad"):
        inspector.inspect(b"")
    assert FakePdfInspector().inspect(b"").page_count == 3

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


def test_element_and_parser_fakes_follow_the_port_contract(new_document: Document) -> None:
    box = Provenance(2, BBox(0, 0, 1, 1))
    docs = FakeDocumentRepository()
    elements = FakeElementRepository(docs)
    docs.save(new_document)
    kept = [Element(ElementKind.TEXT, "a", (box,)), Element(ElementKind.TABLE, "b", (box,))]

    elements.replace(new_document.id, kept)
    assert [s.element for s in elements.list(new_document.id)] == kept
    assert [s.element.text for s in elements.list(new_document.id, page=2)] == ["a", "b"]
    assert elements.list(new_document.id, page=1) == []
    only = elements.list(new_document.id, kinds=frozenset({ElementKind.TABLE}))
    assert [s.element.text for s in only] == ["b"]
    elements.replace(new_document.id, [])
    assert elements.list(new_document.id) == []

    docs.delete(new_document.id)
    with pytest.raises(DocumentGoneError):
        elements.replace(new_document.id, kept)

    parser = FakeParser(ParsedDocument(2, ()), progress=[(1, 2)])
    seen: list[tuple[int, int]] = []
    parser.parse(Path("x.pdf"), lambda done, total: seen.append((done, total)))
    assert seen == [(1, 2)] and parser.paths == [Path("x.pdf")]
    with pytest.raises(KeyError):
        FakeParser(ParsedDocument(1, ()), error=KeyError("boom")).parse(Path("x.pdf"))
