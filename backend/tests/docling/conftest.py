"""Fixtures for the real-Docling tests (`make test-parser`).

These tests run Docling for real, in the same child process the worker uses. They need the
`worker` extra (PyTorch) and the model files (`DOCLING_ARTIFACTS_PATH`, or a first run that
may download them), so they are skipped by default (`-m 'not docling'`). Datasheet fixtures
that are not on disk make their tests skip instead of fail.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from procurement_app.library.adapters.outbound.docling.isolated import IsolatedParser
from procurement_app.library.adapters.outbound.docling.options import docling_options
from procurement_app.library.application.ingestion import ProcessNextJob
from procurement_app.library.domain.models import Document, ParsedDocument, StoredElement
from tests.fakes import (
    FakeBlobStore,
    FakeChunkRepository,
    FakeDocumentRepository,
    FakeElementRepository,
    FakeEmbedder,
    FakeJobQueue,
    FakeKeywordIndex,
    FakeVectorIndex,
    RecordingTelemetry,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CHILD = [sys.executable, "-m", "procurement_app.bootstrap.parse_child"]


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/docling" in str(item.path).replace("\\", "/"):
            item.add_marker(pytest.mark.docling)


@pytest.fixture(scope="session", autouse=True)
def _docling_installed() -> None:
    pytest.importorskip("docling", reason="needs the worker extra: uv sync --extra worker")


class Result:
    """What the worker stores for one PDF, plus the raw parser output."""

    def __init__(self, parsed: ParsedDocument, document: Document, stored: list[StoredElement]):
        self.parsed = parsed
        self.document = document
        self.stored = stored

    @property
    def elements(self) -> list[StoredElement]:
        return self.stored


class _FileBlobs(FakeBlobStore):
    """Serves the PDF under test from wherever it is on disk."""

    pdf: Path = Path()

    def path(self, key: str) -> Path:
        return self.pdf


def run_worker(pdf: Path, ocr_mode: str = "auto", ocr_engine: str = "rapidocr") -> Result:
    """Run the real ingestion use case with the real parser, on fakes for everything else."""
    repo = FakeDocumentRepository()
    queue = FakeJobQueue(max_attempts=1)
    parser = IsolatedParser(
        docling_options(ocr_mode, ocr_engine), command=CHILD, timeout_s=1200, log_level="WARNING"
    )
    elements = FakeElementRepository(repo)
    blobs = _FileBlobs(root=pdf.parent)
    blobs.pdf = pdf
    worker = ProcessNextJob(
        repo,
        queue,
        parser,
        elements,
        blobs,
        FakeChunkRepository(repo),
        FakeVectorIndex(repo),
        FakeKeywordIndex(),
        FakeEmbedder(),
        RecordingTelemetry(),
        max_attempts=1,
    )
    doc = Document.register(uuid4(), pdf.name, uuid4().hex * 2, datetime.now(UTC))
    repo.save(doc)
    queue.enqueue(doc.id, "0" * 32)
    assert worker.run_once() is True
    stored_doc = repo.get(doc.id)
    assert stored_doc is not None
    assert stored_doc.error is None, stored_doc.error
    return Result(ParsedDocument(0, ()), stored_doc, elements.list(doc.id))


@pytest.fixture(scope="session")
def parse_pdf(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., Result]:
    """Parse a PDF once per distinct arguments and reuse the result across tests."""
    cache: dict[tuple[str, str, str], Result] = {}

    def parse(pdf: Path, ocr_mode: str = "auto", ocr_engine: str = "rapidocr") -> Result:
        key = (str(pdf), ocr_mode, ocr_engine)
        if key not in cache:
            cache[key] = run_worker(pdf, ocr_mode, ocr_engine)
        return cache[key]

    return parse


def fixture_path(name: str) -> Path:
    path = FIXTURES / name
    if not path.is_file():
        pytest.skip(f"fixture {name} is not on disk (see tests/fixtures/README.md)")
    return path
