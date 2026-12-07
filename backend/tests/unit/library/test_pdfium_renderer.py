"""PdfiumRenderer on synthetic PDFs generated in code (never the private fixtures)."""

from __future__ import annotations

import io
import threading
from pathlib import Path

import pytest
from PIL import Image

from procurement_app.library.adapters.outbound.pdfium.lock import PDFIUM_LOCK
from procurement_app.library.adapters.outbound.pdfium.renderer import (
    MAX_CROP_PX,
    MAX_REGION_CHARS,
    PdfiumRenderer,
)
from procurement_app.shared.kernel import BBox, PageOutOfRangeError
from tests.pdfs import make_pdf, make_pinout_pdf, make_quadrant_pdf, make_text_pdf

FULL = BBox(0, 0, 1, 1)
PINOUT = BBox(0.1, 0.08, 0.35, 0.25)  # top-left area of make_pinout_pdf(): VDD, CLK, GND


def write(tmp_path: Path, data: bytes, name: str = "doc.pdf") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def open_png(png: bytes) -> Image.Image:
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    image = Image.open(io.BytesIO(png))
    image.load()
    return image.convert("RGB")


def pixel(image: Image.Image, x: int, y: int) -> tuple[int, int, int]:
    value = image.getpixel((x, y))
    assert isinstance(value, tuple) and len(value) == 3
    return value[0], value[1], value[2]


def is_red(pixel: tuple[int, int, int]) -> bool:
    return pixel[0] > 200 and pixel[1] < 60 and pixel[2] < 60


def is_white(pixel: tuple[int, int, int]) -> bool:
    return min(pixel) > 240


# ---------------------------------------------------------------- render_region


def test_crop_matches_the_top_left_quadrant_without_a_y_flip(tmp_path: Path) -> None:
    pdf = write(tmp_path, make_quadrant_pdf())
    renderer = PdfiumRenderer()
    top_left = open_png(renderer.render_region(pdf, 1, BBox(0, 0, 0.5, 0.5), 144))
    bottom_left = open_png(renderer.render_region(pdf, 1, BBox(0, 0.5, 0.5, 1), 144))
    top_right = open_png(renderer.render_region(pdf, 1, BBox(0.5, 0, 1, 0.5), 144))
    assert top_left.size == (200, 200)  # 100 pt at 144 dpi
    assert is_red(pixel(top_left, 100, 100)) and is_red(pixel(top_left, 5, 5))
    assert is_white(pixel(bottom_left, 100, 100))
    assert is_white(pixel(top_right, 100, 100))


def test_crop_size_follows_the_region_and_dpi(tmp_path: Path) -> None:
    pdf = write(tmp_path, make_pdf(1))  # 200 x 200 pt
    image = open_png(PdfiumRenderer().render_region(pdf, 1, BBox(0.25, 0.25, 0.75, 0.5), 144))
    assert image.size == (200, 100)


@pytest.mark.parametrize("dpi", [220, 600])
def test_crops_never_exceed_1600_px_even_on_oversized_pages(tmp_path: Path, dpi: int) -> None:
    pdf = write(tmp_path, make_quadrant_pdf((5000, 3000)))
    image = open_png(PdfiumRenderer().render_region(pdf, 1, FULL, dpi))
    assert max(image.size) <= MAX_CROP_PX
    assert max(image.size) >= MAX_CROP_PX - 1  # shrunk to the cap, not smaller
    assert is_red(pixel(image, 5, 5))


def test_a_tiny_region_still_renders_at_least_one_pixel(tmp_path: Path) -> None:
    pdf = write(tmp_path, make_pdf(1))
    image = open_png(PdfiumRenderer().render_region(pdf, 1, BBox(0.5, 0.5, 0.5006, 0.5006), 72))
    assert min(image.size) >= 1


@pytest.mark.parametrize("page", [0, -1, 3])
def test_page_out_of_range_is_reported(tmp_path: Path, page: int) -> None:
    pdf = write(tmp_path, make_pdf(2))
    renderer = PdfiumRenderer()
    with pytest.raises(PageOutOfRangeError):
        renderer.render_region(pdf, page, FULL, 220)
    with pytest.raises(PageOutOfRangeError):
        renderer.words_in_region(pdf, page, FULL)


def test_a_missing_file_raises_file_not_found(tmp_path: Path) -> None:
    renderer = PdfiumRenderer()
    with pytest.raises(FileNotFoundError):
        renderer.render_region(tmp_path / "gone.pdf", 1, FULL, 220)
    with pytest.raises(FileNotFoundError):
        renderer.words_in_region(tmp_path / "gone.pdf", 1, FULL)


def test_invalid_dpi_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="dpi"):
        PdfiumRenderer().render_region(write(tmp_path, make_pdf(1)), 1, FULL, 0)


# ---------------------------------------------------------------- words_in_region


def test_words_in_the_pinout_region_are_extracted(tmp_path: Path) -> None:
    pdf = write(tmp_path, make_pinout_pdf())
    renderer = PdfiumRenderer()
    text = renderer.words_in_region(pdf, 1, PINOUT)
    assert text == "VDD 10 CLK 6 GND 5"
    assert "Ordering" not in text
    assert "Ordering information" in renderer.words_in_region(pdf, 1, FULL)


def test_a_region_without_text_gives_an_empty_string(tmp_path: Path) -> None:
    pdf = write(tmp_path, make_pinout_pdf())
    assert PdfiumRenderer().words_in_region(pdf, 1, BBox(0.6, 0.4, 0.9, 0.6)) == ""


def test_symbol_font_glyphs_are_decoded(tmp_path: Path) -> None:
    data = make_text_pdf([("R", 100, 700)], symbol_words=[("mWq", 140, 700)])
    text = PdfiumRenderer().words_in_region(write(tmp_path, data), 1, FULL)
    assert text.replace(" ", "") == "R\u00b5\u2126\u03b8"  # R, micro, ohm, theta


@pytest.mark.parametrize(
    ("rotate", "topleft_text_box", "botright_text_box"),
    [
        (0, BBox(0, 0, 0.5, 0.5), BBox(0.5, 0.5, 1, 1)),
        (90, BBox(0.5, 0, 1, 0.5), BBox(0, 0.5, 0.5, 1)),
        (180, BBox(0.5, 0.5, 1, 1), BBox(0, 0, 0.5, 0.5)),
        (270, BBox(0, 0.5, 0.5, 1), BBox(0.5, 0, 1, 0.5)),
    ],
)
def test_words_follow_the_displayed_orientation_of_rotated_pages(
    tmp_path: Path, rotate: int, topleft_text_box: BBox, botright_text_box: BBox
) -> None:
    data = make_text_pdf([("ALPHA", 20, 770), ("OMEGA", 500, 20)], rotate=rotate)
    pdf = write(tmp_path, data)
    renderer = PdfiumRenderer()
    assert renderer.words_in_region(pdf, 1, topleft_text_box) == "ALPHA"
    assert renderer.words_in_region(pdf, 1, botright_text_box) == "OMEGA"


def test_whitespace_is_collapsed(tmp_path: Path) -> None:
    data = make_text_pdf([("alpha     beta", 20, 700)])
    assert PdfiumRenderer().words_in_region(write(tmp_path, data), 1, FULL) == "alpha beta"


def test_words_are_capped(tmp_path: Path) -> None:
    lines = [(f"{'w' * 90}{i:02d}", 5, 785 - 7 * i) for i in range(100)]
    data = make_text_pdf(lines, font_size=5)
    text = PdfiumRenderer().words_in_region(write(tmp_path, data), 1, FULL)
    assert len(text) == MAX_REGION_CHARS


def test_pdfium_calls_hold_the_shared_lock(tmp_path: Path) -> None:
    pdf = write(tmp_path, make_pinout_pdf())
    done = threading.Event()

    def work() -> None:
        PdfiumRenderer().words_in_region(pdf, 1, FULL)
        PdfiumRenderer().render_region(pdf, 1, FULL, 72)
        done.set()

    with PDFIUM_LOCK:
        thread = threading.Thread(target=work)
        thread.start()
        assert not done.wait(0.2)  # blocked while another PDFium user holds the lock
    assert done.wait(10)
    thread.join()
