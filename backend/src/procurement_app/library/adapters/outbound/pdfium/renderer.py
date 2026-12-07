"""Page-region rendering and text-layer words with pypdfium2.

One adapter, two ports: it satisfies Library's `PageImageRenderer` (Phase 2b figure
enrichment) and Diagram's `PageRenderer` (region questions). Bootstrap passes the same
object to both; the contexts never import each other.

Every pypdfium2 call runs while holding `PDFIUM_LOCK` (see `lock.py`), from opening the
document until it is closed. Boxes are `shared.kernel.BBox`: normalized [0, 1], top-left
origin, in the orientation the page is displayed in; the conversion to PDF points happens
here, once.
"""

from __future__ import annotations

import ctypes
import io
import math
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from procurement_app.library.adapters.outbound.pdfium.lock import PDFIUM_LOCK
from procurement_app.library.domain.parsing import remap_symbol
from procurement_app.shared.kernel import BBox, PageOutOfRangeError

MAX_CROP_PX = 1600  # long side of a rendered crop: bounds payload size and vision token cost
MAX_REGION_CHARS = 4000  # cap on the text-layer words handed to the vision prompt
_PT_PER_INCH = 72.0
_EDGE_EPSILON = 1e-6  # keeps a crop edge from rounding up one pixel too far
_FONT_NAME_BYTES = 256
_WHITESPACE = frozenset(" \t\r\n\u00a0")


class PdfiumRenderer:
    """Implements `library.PageImageRenderer` and `diagram.PageRenderer`."""

    def render_region(self, pdf_path: Path, page: int, bbox: BBox, dpi: int) -> bytes:
        """PNG bytes of `bbox` on 1-based `page`, at `dpi` but never above 1,600 px per side."""
        if dpi < 1:
            raise ValueError("dpi must be >= 1")
        _require_file(pdf_path)
        with PDFIUM_LOCK:
            document = pdfium.PdfDocument(str(pdf_path))
            try:
                pdf_page = _load_page(document, page)
                try:
                    return _render(pdf_page, bbox, dpi)
                finally:
                    pdf_page.close()
            finally:
                document.close()

    def words_in_region(self, pdf_path: Path, page: int, bbox: BBox) -> str:
        """Text-layer words whose characters sit inside `bbox`, in reading-stream order."""
        _require_file(pdf_path)
        with PDFIUM_LOCK:
            document = pdfium.PdfDocument(str(pdf_path))
            try:
                pdf_page = _load_page(document, page)
                try:
                    return _words(pdf_page, bbox)
                finally:
                    pdf_page.close()
            finally:
                document.close()


def _require_file(pdf_path: Path) -> None:
    """pdfium reports a missing file as a generic load error; callers expect this one."""
    if not pdf_path.is_file():
        raise FileNotFoundError(pdf_path.name)


def _load_page(document: pdfium.PdfDocument, page: int) -> pdfium.PdfPage:
    """The caller holds PDFIUM_LOCK."""
    if not 1 <= page <= len(document):
        raise PageOutOfRangeError(f"page {page} is outside 1..{len(document)}")
    return document[page - 1]


def _render(pdf_page: pdfium.PdfPage, bbox: BBox, dpi: int) -> bytes:
    """The caller holds PDFIUM_LOCK. `pdf_page.render` crops in the displayed orientation."""
    width, height = pdf_page.get_size()  # PDF points, after rotation
    region = max((bbox.x1 - bbox.x0) * width, (bbox.y1 - bbox.y0) * height)
    scale = min(dpi / _PT_PER_INCH, MAX_CROP_PX / region)
    # pypdfium2 rounds every crop edge up to whole pixels, which can leave a tiny region
    # with no pixels at all. Decide the pixel box here (at least 1 x 1) and pass crop
    # amounts that round back to exactly those pixels.
    page_w, page_h = math.ceil(width * scale), math.ceil(height * scale)
    left = min(math.floor(bbox.x0 * page_w), page_w - 1)
    top = min(math.floor(bbox.y0 * page_h), page_h - 1)
    right = min(max(math.ceil(bbox.x1 * page_w), left + 1), page_w)
    bottom = min(max(math.ceil(bbox.y1 * page_h), top + 1), page_h)
    cut = tuple(
        max(px - _EDGE_EPSILON, 0.0) / scale for px in (left, page_h - bottom, page_w - right, top)
    )
    image = pdf_page.render(scale=scale, crop=cut).to_pil()
    if max(image.size) > MAX_CROP_PX:  # a rounded-up edge can add one pixel
        ratio = MAX_CROP_PX / max(image.size)
        image = image.resize((max(1, int(image.width * ratio)), max(1, int(image.height * ratio))))
    out = io.BytesIO()
    image.convert("RGB").save(out, format="PNG")
    return out.getvalue()


def _user_rect(
    bbox: BBox, rotation: int, box: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    """`bbox` (displayed orientation, top-left origin) as (left, bottom, right, top) in the
    page's unrotated user space, where `box` = (left, bottom, right, top) is the page box."""
    left, bottom, right, top = box
    w, h = right - left, top - bottom

    def point(nx: float, ny: float) -> tuple[float, float]:
        if rotation == 90:
            return left + ny * w, bottom + nx * h
        if rotation == 180:
            return right - nx * w, bottom + ny * h
        if rotation == 270:
            return right - ny * w, top - nx * h
        return left + nx * w, top - ny * h

    ax, ay = point(bbox.x0, bbox.y0)
    bx, by = point(bbox.x1, bbox.y1)
    return min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)


def _words(pdf_page: pdfium.PdfPage, bbox: BBox) -> str:
    """The caller holds PDFIUM_LOCK."""
    left, bottom, right, top = _user_rect(
        bbox, pdf_page.get_rotation() % 360, pdf_page.get_cropbox()
    )
    textpage = pdf_page.get_textpage()
    try:
        out: list[str] = []
        for index in range(textpage.count_chars()):
            code = pdfium_c.FPDFText_GetUnicode(textpage.raw, index)
            char = chr(code) if 0 < code <= 0x10FFFF else ""
            if not char:
                continue
            if char in _WHITESPACE:
                out.append(" ")
                continue
            c_left, c_bottom, c_right, c_top = textpage.get_charbox(index)
            center_x, center_y = (c_left + c_right) / 2, (c_bottom + c_top) / 2
            if not (left <= center_x <= right and bottom <= center_y <= top):
                out.append(" ")  # keeps words that were not neighbours apart
                continue
            font = ctypes.create_string_buffer(_FONT_NAME_BYTES)
            pdfium_c.FPDFText_GetFontInfo(textpage.raw, index, font, _FONT_NAME_BYTES, None)
            if b"symbol" in font.value.lower():
                char = remap_symbol(char)
            out.append(char)
        return _clean("".join(out))
    finally:
        textpage.close()


def _clean(text: str) -> str:
    """Strip NULs, collapse whitespace, cap the length."""
    return " ".join(text.replace("\x00", "").split())[:MAX_REGION_CHARS]
