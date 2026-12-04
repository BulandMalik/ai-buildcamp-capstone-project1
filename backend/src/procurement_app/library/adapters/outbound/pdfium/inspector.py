"""PdfInspector with pypdfium2: page count and encryption, read from the bytes."""

from __future__ import annotations

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from procurement_app.library.adapters.outbound.pdfium.lock import PDFIUM_LOCK
from procurement_app.library.application.ports import PdfInfo
from procurement_app.library.domain.upload import CorruptPdfError, EncryptedPdfError

_NO_SECURITY_HANDLER = -1  # FPDF_GetSecurityHandlerRevision result for an unencrypted file


class PdfiumInspector:
    """Opens the PDF with pdfium for as long as it takes to count the pages.

    Note: this runs in the API process on untrusted bytes. Phase 2 does the heavy parsing
    in the worker; here pdfium only loads the document structure. Concurrent uploads wait
    for each other on `PDFIUM_LOCK`.
    """

    def inspect(self, data: bytes) -> PdfInfo:
        with PDFIUM_LOCK:
            page_count, encrypted = _read(data)
        if page_count < 1:
            raise CorruptPdfError("the PDF has no pages")
        return PdfInfo(page_count=page_count, encrypted=encrypted)


def _read(data: bytes) -> tuple[int, bool]:
    """Page count and encryption flag. The caller holds PDFIUM_LOCK."""
    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        if exc.err_code == pdfium_c.FPDF_ERR_PASSWORD:
            raise EncryptedPdfError(
                "the PDF is password protected; upload an unprotected copy"
            ) from exc
        raise CorruptPdfError("the PDF is damaged or not a valid PDF file") from exc
    try:
        encrypted = pdfium_c.FPDF_GetSecurityHandlerRevision(document.raw) != (_NO_SECURITY_HANDLER)
        return len(document), encrypted
    finally:
        document.close()
