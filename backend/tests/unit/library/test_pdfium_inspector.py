from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from procurement_app.library.adapters.outbound.pdfium.inspector import PdfiumInspector
from procurement_app.library.adapters.outbound.pdfium.lock import PDFIUM_LOCK
from procurement_app.library.application.ports import PdfInfo
from procurement_app.library.domain.upload import CorruptPdfError, EncryptedPdfError
from tests.pdfs import make_encrypted_pdf, make_pdf


def test_reports_page_count() -> None:
    assert PdfiumInspector().inspect(make_pdf(3)) == PdfInfo(page_count=3, encrypted=False)


def test_owner_password_only_file_is_reported_as_encrypted() -> None:
    info = PdfiumInspector().inspect(make_encrypted_pdf())
    assert info == PdfInfo(page_count=1, encrypted=True)


def test_file_that_needs_a_password_raises_encrypted() -> None:
    with pytest.raises(EncryptedPdfError, match="password"):
        PdfiumInspector().inspect(make_encrypted_pdf("s3cret"))


@pytest.mark.parametrize(
    "data",
    [b"%PDF-1.7 but not really", b"plain text", make_pdf(1)[:200]],
    ids=["bad-body", "text", "truncated"],
)
def test_garbage_is_corrupt(data: bytes) -> None:
    with pytest.raises(CorruptPdfError):
        PdfiumInspector().inspect(data)


def _outcome(inspector: PdfiumInspector, data: bytes) -> PdfInfo | type[Exception]:
    try:
        return inspector.inspect(data)
    except (CorruptPdfError, EncryptedPdfError) as exc:
        return type(exc)


def test_parallel_inspections_are_all_classified_correctly() -> None:
    """PDFium is not thread-safe; the upload endpoint runs in a thread pool (S1)."""
    cases: list[tuple[bytes, PdfInfo | type[Exception]]] = [
        (make_pdf(300), PdfInfo(page_count=300)),
        (make_pdf(3), PdfInfo(page_count=3)),
        (make_encrypted_pdf(), PdfInfo(page_count=1, encrypted=True)),
        (make_encrypted_pdf("s3cret"), EncryptedPdfError),
        (make_pdf(5)[:200], CorruptPdfError),
        (b"%PDF-1.7 but not really", CorruptPdfError),
    ]
    work = cases * 100
    inspector = PdfiumInspector()
    barrier = threading.Barrier(32)

    def run(index: int) -> PdfInfo | type[Exception]:
        if index < 32:
            barrier.wait(timeout=10)  # start the first wave together
        return _outcome(inspector, work[index][0])

    with ThreadPoolExecutor(max_workers=32) as pool:
        results = list(pool.map(run, range(len(work))))

    wanted = [want for _, want in work]
    wrong = [
        (i, got) for i, (got, want) in enumerate(zip(results, wanted, strict=True)) if got != want
    ]
    assert wrong == []
    assert _outcome(inspector, make_pdf(2)) == PdfInfo(page_count=2)  # pdfium still healthy


def test_inspect_waits_for_the_shared_pdfium_lock() -> None:
    pdf = make_pdf(1)
    done = threading.Event()

    def inspect() -> None:
        PdfiumInspector().inspect(pdf)
        done.set()

    with PDFIUM_LOCK:
        thread = threading.Thread(target=inspect)
        thread.start()
        assert not done.wait(0.2)  # blocked while another PDFium user holds the lock
    assert done.wait(5)
    thread.join()
