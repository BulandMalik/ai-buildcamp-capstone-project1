"""Acceptance checks that need the real parser (Docling + models). `make test-parser`.

Every test names the acceptance criterion of the Phase 2 plan it covers. Datasheet fixtures
are private; the tests read them through Docling, never print them.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from procurement_app.library.domain.models import ElementKind
from procurement_app.library.domain.parsing import parse_notes
from procurement_app.shared.kernel import ContentSource
from tests.docling.conftest import Result, fixture_path
from tests.pdfs import make_raster_label_pdf, make_scanned_pdf

pytestmark = pytest.mark.docling

Parse = Callable[..., Result]


def of_kind(result: Result, kind: ElementKind, page: int | None = None) -> list[str]:
    return [
        s.element.text
        for s in result.stored
        if s.element.kind is kind
        and (page is None or any(p.page == page for p in s.element.provenance))
    ]


def all_text(result: Result, page: int) -> str:
    return "\n".join(
        s.element.text for s in result.stored if any(p.page == page for p in s.element.provenance)
    )


# ------------------------------------------------------------------ AC1: SiT7101 (skips if absent)


def test_sit7101_structure(parse_pdf: Parse) -> None:  # AC1
    result = parse_pdf(fixture_path("sit7101.pdf"))
    assert result.document.page_count == 16
    tables = [s.element for s in result.stored if s.element.kind is ElementKind.TABLE]
    assert len(tables) >= 10
    assert len(of_kind(result, ElementKind.FIGURE)) >= 10
    table_2 = [t for t in tables if t.label == "Table 2"]
    assert len(table_2) == 1, "Table 2 continues on page 4 and must be one element"
    assert {p.page for p in table_2[0].provenance} >= {3, 4}
    assert not [s for s in result.stored if "Rev 1.0" in s.element.text]
    assert not [s for s in result.stored if s.element.kind is ElementKind.PAGE_FURNITURE]
    # The legal footer: agents may not read the fixture, so it is found by what it is, a long
    # text printed on every page. No element text of 40+ characters may repeat on 3+ pages.
    pages_of: dict[str, set[int]] = {}
    for s in result.stored:
        text = " ".join(s.element.text.split()).casefold()
        if len(text) >= 40 and s.element.kind is not ElementKind.TABLE:
            pages_of.setdefault(text, set()).update(p.page for p in s.element.provenance)
    repeated = [t[:60] for t, pages in pages_of.items() if len(pages) >= 3]
    assert not repeated, f"page furniture (legal footer?) kept as elements: {repeated}"


# ------------------------------------------------------------------ AC2: boxes and pages


@pytest.mark.parametrize("name", ["esd5581-rev6.pdf", "esd5581-rev10.pdf", "pds3200.pdf"])
def test_every_element_has_a_valid_page_and_box(parse_pdf: Parse, name: str) -> None:  # AC2
    result = parse_pdf(fixture_path(name))
    page_count = result.document.page_count
    assert page_count is not None and result.stored
    for stored in result.stored:
        for p in stored.element.provenance:
            assert 1 <= p.page <= page_count
            b = p.bbox
            assert 0 <= b.x0 < b.x1 <= 1 and 0 <= b.y0 < b.y1 <= 1


# ------------------------------------------------------------------ AC3: born-digital, no OCR


def test_born_digital_pages_produce_no_ocr_elements(parse_pdf: Parse) -> None:  # AC3
    result = parse_pdf(fixture_path("esd5581-rev6.pdf"))
    assert [s for s in result.stored if s.element.source is ContentSource.OCR] == []


# ------------------------------------------------------------------ AC4 and AC5: OCR


def test_a_raster_label_on_a_digital_page_is_read_by_ocr(
    parse_pdf: Parse, tmp_path: Path
) -> None:  # AC4
    pdf = tmp_path / "label.pdf"
    pdf.write_bytes(make_raster_label_pdf("Pinout of the device", "VCC GND SDA"))

    result = parse_pdf(pdf)

    ocr_text = " ".join(
        s.element.text for s in result.stored if s.element.source is ContentSource.OCR
    ).upper()
    assert "VCC" in ocr_text and "GND" in ocr_text
    born_digital = [s for s in result.stored if "Pinout" in s.element.text]
    assert born_digital and all(s.element.source is ContentSource.TEXT_LAYER for s in born_digital)


def test_a_scanned_page_gets_text_in_auto_mode(parse_pdf: Parse, tmp_path: Path) -> None:  # AC5
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(make_scanned_pdf("Total supply current 25 mA"))

    result = parse_pdf(pdf)

    text = " ".join(s.element.text for s in result.stored).lower()
    assert "supply" in text and "current" in text
    assert all(s.element.source is ContentSource.OCR for s in result.stored if s.element.text)


# ------------------------------------------------------------------ AC6: Symbol-font glyphs


def test_esd5581_rev10_symbol_font_characters_are_decoded(parse_pdf: Parse) -> None:  # AC6
    result = parse_pdf(fixture_path("esd5581-rev10.pdf"))
    tables = "\n".join(of_kind(result, ElementKind.TABLE, page=2))
    for good in ("0.1 \u00b5A", "8/20 \u00b5s", "0.22 \u03a9", "R\u03b8JA"):
        assert good in tables, f"{good!r} missing from the page 2 tables"
    for bad in ("0.1 mA", "8/20 ms", "0.22 W", "RqJA"):
        assert bad not in tables, f"{bad!r} (undecoded Symbol font) in the page 2 tables"


# ------------------------------------------------------------------ AC7: revisions


@pytest.mark.parametrize(
    ("name", "revision"),
    [
        ("esd5581-rev6.pdf", "Rev. 6"),
        ("esd5581-rev10.pdf", "Rev. 10"),
        ("pds3200.pdf", "Rev. 20-2"),
    ],
)
def test_revisions_are_stored_on_the_document(
    parse_pdf: Parse, name: str, revision: str
) -> None:  # AC7
    assert parse_pdf(fixture_path(name)).document.metadata.revision == revision


# ------------------------------------------------------------------ AC8: spans and footnotes


def test_pds3200_spanning_values_and_row_notes(parse_pdf: Parse) -> None:  # AC8
    result = parse_pdf(fixture_path("pds3200.pdf"))
    tables = [
        s.element.table
        for s in result.stored
        if s.element.kind is ElementKind.TABLE
        and s.element.table is not None
        and any(p.page == 2 for p in s.element.provenance)
    ]
    rows = [(row, t.notes_for(i)) for t in tables for i, row in enumerate(t.rows)]

    for name in ("VRRM", "VRWM", "VR"):
        matching = [r for r, _ in rows if r and r[0].replace(" ", "").upper().startswith(name)]
        assert any("200" in cell for r in matching for cell in r), f"no 200 V in a {name} row"

    theta = [(r, notes) for r, notes in rows if r and "JA" in r[0].upper()]
    assert theta, "no RthetaJA rows found"
    footnotes: dict[int, str] = {}
    for s in result.stored:
        e = s.element
        if e.kind is ElementKind.FOOTNOTE and e.provenance and e.provenance[0].page == 2:
            footnotes.update(parse_notes(e.text))
    assert {6, 7, 8} <= footnotes.keys(), f"footnote numbers on page 2: {sorted(footnotes)}"
    attached = {n for _, notes in theta for n in notes}
    for number in (6, 7, 8):
        assert footnotes[number] in attached, f"note {number} is not on a RthetaJA row"
