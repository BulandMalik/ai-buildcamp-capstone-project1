"""Runs Docling itself. Imported only by the child process (`bootstrap/parse_child.py`).

A thin shell on purpose: build the converter from `DoclingOptions`, convert the PDF a few
pages at a time (memory stays bounded and progress has steps), pull the text lines and
Symbol-font characters out of each batch's parsed pages, and hand everything to
`translate.py`, where the logic lives and is tested. It is not part of `make ai-test`
(PyTorch and model files); `make test-parser` runs it for real.

Model files are never downloaded here: the worker image bakes them in and sets
`HF_HUB_OFFLINE=1`; `DOCLING_ARTIFACTS_PATH` points Docling at them.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from docling.datamodel.base_models import ConversionStatus, InputFormat
from docling.datamodel.pipeline_options import (
    OcrMode,
    PdfPipelineOptions,
    RapidOcrOptions,
    TesseractCliOcrOptions,
)
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling.utils.locks import pypdfium2_lock

from procurement_app.library.adapters.outbound.docling.options import OCR_FULL_PAGE, DoclingOptions
from procurement_app.library.adapters.outbound.docling.translate import (
    PageCell,
    SectionState,
    SymbolChar,
    translate,
)
from procurement_app.library.application.ports import ParseFailedError
from procurement_app.library.domain.models import Element, ParsedDocument

logger = logging.getLogger(__name__)

_CONTEXT_CHARS = 4  # characters kept on each side of a Symbol character


def build_pipeline_options(options: DoclingOptions) -> PdfPipelineOptions:
    mode = (
        OcrMode.FULL_PAGE if options.ocr_mode == OCR_FULL_PAGE else OcrMode.PDF_AWARE_LAYOUT_REGIONS
    )
    ocr: RapidOcrOptions | TesseractCliOcrOptions
    if options.ocr_engine == "tesseract":
        ocr = TesseractCliOcrOptions(lang=["eng"], mode=mode)  # only English is installed
    else:
        # The torch backend: torch ships with Docling, onnxruntime would be a new dependency.
        ocr = RapidOcrOptions(backend="torch", mode=mode)
    return PdfPipelineOptions(
        do_ocr=options.do_ocr,
        ocr_options=ocr,
        do_table_structure=options.table_structure,
        do_formula_enrichment=options.formula_enrichment,
        generate_parsed_pages=True,  # keeps the text lines and characters (fonts, OCR flag)
        generate_picture_images=False,
    )


def count_pages(pdf_path: Path) -> int:
    # Docling's own lock: its backends serialize their pypdfium2 calls on it, so ours must too.
    with pypdfium2_lock:
        document = pdfium.PdfDocument(str(pdf_path))
        try:
            return len(document)
        finally:
            document.close()


def _page_cells(page_no: int, parsed: Any) -> list[PageCell]:
    cells = []
    for cell in parsed.textline_cells:
        box = cell.rect.to_bounding_box()
        cells.append(
            PageCell(
                page=page_no,
                text=cell.text,
                left=box.l,
                top=box.t,
                right=box.r,
                bottom=box.b,
                origin=box.coord_origin.name,
                from_ocr=bool(cell.from_ocr),
            )
        )
    return cells


def _symbol_chars(page_no: int, parsed: Any) -> list[SymbolChar]:
    """Characters whose font name contains "Symbol", with their neighbours for placement."""
    chars: Sequence[Any] = parsed.char_cells
    found = []
    for i, cell in enumerate(chars):
        if "symbol" not in (getattr(cell, "font_name", None) or "").lower():
            continue
        box = cell.rect.to_bounding_box()
        found.append(
            SymbolChar(
                page=page_no,
                char=cell.text,
                before="".join(c.text for c in chars[max(0, i - _CONTEXT_CHARS) : i]),
                after="".join(c.text for c in chars[i + 1 : i + 1 + _CONTEXT_CHARS]),
                left=box.l,
                top=box.t,
                right=box.r,
                bottom=box.b,
                origin=box.coord_origin.name,
            )
        )
    return found


def _has_text_layer(parsed: Any) -> bool:
    return any(not cell.from_ocr for cell in parsed.textline_cells) or bool(parsed.char_cells)


def convert_pdf(
    pdf_path: Path,
    options: DoclingOptions,
    on_progress: Callable[[int, int], None] | None = None,
) -> ParsedDocument:
    """Parse the whole PDF; `on_progress(pages_done, pages_total)` after each batch."""
    total = count_pages(pdf_path)
    converter = DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=build_pipeline_options(options))
        }
    )
    elements: list[Element] = []
    without_text_layer: list[int] = []
    state = SectionState()
    for first in range(1, total + 1, options.batch_pages):
        last = min(total, first + options.batch_pages - 1)
        result = converter.convert(pdf_path, page_range=(first, last), raises_on_error=True)
        if result.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
            raise ParseFailedError(f"Docling ended with status {result.status.value}")
        cells: list[PageCell] = []
        symbols: list[SymbolChar] = []
        for page in result.pages:
            if page.parsed_page is None:
                continue
            cells += _page_cells(page.page_no, page.parsed_page)
            symbols += _symbol_chars(page.page_no, page.parsed_page)
            if not _has_text_layer(page.parsed_page):
                without_text_layer.append(page.page_no)
        translated = translate(result.document, cells, symbols, state)
        elements += translated.elements
        state = translated.state
        if translated.skipped:
            logger.warning(
                "pages %d-%d: %d items had no usable box", first, last, translated.skipped
            )
        if on_progress is not None:
            on_progress(last, total)
    return ParsedDocument(total, tuple(elements), tuple(without_text_layer))
