"""Published language between contexts, checked statically by mypy.

Library's published use cases must satisfy the ports that Q&A and Diagram declare.
If either side changes shape, `make ai-test` fails here at type-check time.
"""

from __future__ import annotations

from pathlib import Path

from procurement_app.diagram.application.ports import DocumentFileLocator
from procurement_app.library.application.ports import PageImageRenderer
from procurement_app.library.application.published import DocumentFiles, SearchPassages
from procurement_app.qa.application.ports import PassageSearch
from tests.fakes import (
    FakeBlobStore,
    FakeChunkRepository,
    FakeDocumentRepository,
    FakeEmbedder,
    FakeKeywordIndex,
    FakePageRenderer,
    FakeVectorIndex,
)


def test_library_satisfies_qa_and_diagram_ports(tmp_path: Path) -> None:
    repo = FakeDocumentRepository()
    search: PassageSearch = SearchPassages(
        FakeEmbedder(), FakeVectorIndex(), FakeKeywordIndex(), FakeChunkRepository(), repo
    )
    files: DocumentFileLocator = DocumentFiles(repo, FakeBlobStore(root=tmp_path))
    assert search.search("anything", [], 5) == []
    assert files is not None


def test_one_pdf_renderer_serves_library_and_diagram() -> None:
    """Library owns the pdfium renderer adapter; bootstrap passes the same object to
    Diagram's PageRenderer port. Both ports must keep the same render signature."""
    from procurement_app.diagram.application.ports import PageRenderer

    renderer = FakePageRenderer()
    as_library: PageImageRenderer = renderer
    as_diagram: PageRenderer = renderer
    assert as_library is as_diagram
