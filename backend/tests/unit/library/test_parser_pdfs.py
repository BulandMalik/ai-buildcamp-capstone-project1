"""The synthetic PDFs the real-parser tests rely on look the way those tests assume."""

from __future__ import annotations

import pypdfium2 as pdfium

from procurement_app.library.adapters.outbound.pdfium.lock import PDFIUM_LOCK
from tests.pdfs import make_raster_label_pdf, make_scanned_pdf


def text_layer(data: bytes) -> str:
    with PDFIUM_LOCK:
        document = pdfium.PdfDocument(data)
        try:
            return str(document[0].get_textpage().get_text_range())
        finally:
            document.close()


def test_the_raster_label_page_has_body_text_but_the_label_is_only_pixels() -> None:
    data = make_raster_label_pdf("Pinout of the device", "VCC GND SDA")
    layer = text_layer(data)
    assert "Pinout of the device" in layer and "VCC" not in layer


def test_the_scanned_page_has_no_text_layer() -> None:
    assert text_layer(make_scanned_pdf("Total supply current 25 mA")).strip() == ""
