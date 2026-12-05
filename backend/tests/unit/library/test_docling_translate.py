"""Docling document -> app elements, on documents built in code (docling-core only)."""

from __future__ import annotations

from docling_core.types.doc import (
    BoundingBox,
    CoordOrigin,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
    Size,
    TableCell,
)
from docling_core.types.doc import TableData as DoclingTableData
from docling_core.types.doc.document import ContentLayer

from procurement_app.library.adapters.outbound.docling.translate import (
    PageCell,
    SectionState,
    SymbolChar,
    fix_symbols,
    label_of,
    translate,
)
from procurement_app.library.domain.models import ElementKind
from procurement_app.shared.kernel import ContentSource

W, H = 600.0, 800.0


def new_doc(pages: int = 2) -> DoclingDocument:
    doc = DoclingDocument(name="test")
    for n in range(1, pages + 1):
        doc.add_page(page_no=n, size=Size(width=W, height=H))
    return doc


def prov(page: int, l: float, t: float, r: float, b: float) -> ProvenanceItem:  # noqa: E741
    """A bottom-left-origin box in points (t is the larger y), as Docling reports it."""
    return ProvenanceItem(
        page_no=page,
        bbox=BoundingBox(l=l, t=t, r=r, b=b, coord_origin=CoordOrigin.BOTTOMLEFT),
        charspan=(0, 0),
    )


TOP = (60.0, 780.0, 540.0, 740.0)  # near the top of the page
MIDDLE = (60.0, 450.0, 540.0, 400.0)
LOW = (60.0, 200.0, 540.0, 150.0)


def cell(
    text: str, row: int, col: int, *, header: bool = False, rows: int = 1, cols: int = 1
) -> TableCell:
    return TableCell(
        text=text,
        start_row_offset_idx=row,
        end_row_offset_idx=row + rows,
        start_col_offset_idx=col,
        end_col_offset_idx=col + cols,
        row_span=rows,
        col_span=cols,
        column_header=header,
        bbox=BoundingBox(
            l=60, t=700 - 20 * row, r=300, b=680 - 20 * row, coord_origin=CoordOrigin.BOTTOMLEFT
        ),
    )


def test_label_of_normalizes_captions() -> None:
    assert label_of("Table 2. Electrical (continued)") == "Table 2"
    assert label_of("  TABLE 10 Foo") == "Table 10"
    assert label_of("Fig. 7 Pinout") == "Figure 7"
    assert label_of("Figure 3A: curve") == "Figure 3A"
    assert label_of("Typical curves") is None
    assert label_of(None) is None


def test_text_kinds_boxes_pages_and_empty_text() -> None:
    doc = new_doc()
    doc.add_text(label=DocItemLabel.TEXT, text="  Body   text  ", prov=prov(1, *MIDDLE))
    doc.add_text(label=DocItemLabel.LIST_ITEM, text="item", prov=prov(2, *LOW))
    doc.add_text(label=DocItemLabel.FOOTNOTE, text="6. note", prov=prov(2, *TOP))
    doc.add_text(label=DocItemLabel.PAGE_FOOTER, text="onsemi.com", prov=prov(1, *LOW))
    doc.add_text(label=DocItemLabel.CAPTION, text="Figure 1. x", prov=prov(1, *TOP))
    doc.add_text(label=DocItemLabel.FORMULA, text="E=mc2", prov=prov(1, *LOW))
    doc.add_text(label=DocItemLabel.TEXT, text="   ", prov=prov(1, *TOP))

    result = translate(doc)

    assert [(e.kind, e.text) for e in result.elements] == [
        (ElementKind.TEXT, "Body text"),
        (ElementKind.LIST_ITEM, "item"),
        (ElementKind.FOOTNOTE, "6. note"),
        (ElementKind.PAGE_FURNITURE, "onsemi.com"),
        (ElementKind.CAPTION, "Figure 1. x"),
        (ElementKind.FORMULA, "E=mc2"),
    ]
    first = result.elements[0].provenance[0]
    assert first.page == 1
    # Middle box: t=450, b=400 on an 800 pt page, bottom-left origin -> y from 350/800 to 400/800.
    assert (first.bbox.x0, first.bbox.x1) == (0.1, 0.9)
    assert (first.bbox.y0, first.bbox.y1) == (350 / H, 400 / H)
    assert all(e.source is ContentSource.TEXT_LAYER for e in result.elements)


def test_headings_build_the_section_path_and_carry_over_between_batches() -> None:
    doc = new_doc()
    doc.add_title(text="ESD5581", prov=prov(1, *TOP))
    h1 = doc.add_heading(text="Electrical", level=1, prov=prov(1, *MIDDLE))
    doc.add_heading(text="Limits", level=2, parent=h1, prov=prov(1, *LOW))
    doc.add_text(label=DocItemLabel.TEXT, text="under limits", prov=prov(2, *TOP))
    doc.add_heading(text="Packaging", level=1, prov=prov(2, *MIDDLE))
    doc.add_text(label=DocItemLabel.TEXT, text="in packaging", prov=prov(2, *LOW))

    result = translate(doc)
    paths = {e.text: e.section_path for e in result.elements}

    assert paths["ESD5581"] == ("ESD5581",)
    assert paths["Electrical"] == ("ESD5581", "Electrical")
    assert paths["Limits"] == ("ESD5581", "Electrical", "Limits")
    assert paths["under limits"] == ("ESD5581", "Electrical", "Limits")
    assert paths["in packaging"] == ("ESD5581", "Packaging")
    assert [e.kind for e in result.elements][:3] == [ElementKind.HEADING] * 3
    assert result.state == SectionState(("ESD5581", "Packaging"), has_title=True)

    follow_on = new_doc()
    follow_on.add_text(label=DocItemLabel.TEXT, text="next batch", prov=prov(1, *MIDDLE))
    carried = translate(follow_on, state=result.state)
    assert carried.elements[0].section_path == ("ESD5581", "Packaging")


def test_items_without_a_usable_box_are_skipped_and_counted() -> None:
    doc = new_doc(1)
    doc.add_text(label=DocItemLabel.TEXT, text="degenerate", prov=prov(1, 100, 500, 100, 400))
    doc.add_text(label=DocItemLabel.TEXT, text="no page", prov=prov(5, *MIDDLE))
    doc.add_text(label=DocItemLabel.TEXT, text="fine", prov=prov(1, *MIDDLE))

    result = translate(doc)

    assert [e.text for e in result.elements] == ["fine"]
    assert result.skipped == 2


def test_furniture_layer_items_are_kept_for_the_metadata() -> None:
    doc = new_doc(1)
    doc.add_text(
        label=DocItemLabel.PAGE_FOOTER,
        text="Rev. 6",
        prov=prov(1, *LOW),
        content_layer=ContentLayer.FURNITURE,
    )
    assert [e.kind for e in translate(doc).elements] == [ElementKind.PAGE_FURNITURE]


def test_tables_expand_spans_split_the_header_and_carry_the_label() -> None:
    doc = new_doc(1)
    cells = [
        cell("Parameter", 0, 0, header=True, rows=2),
        cell("Limits", 0, 1, header=True, cols=2),
        cell("Min", 1, 1, header=True),
        cell("Max", 1, 2, header=True),
        cell("VF", 2, 0),
        cell("0.6", 2, 1),
        cell("0.9", 2, 2),
        cell("Group", 3, 0, rows=2),
        cell("a", 3, 1),
        cell("b", 3, 2),
        cell("c", 4, 1),
        cell("d", 4, 2),
    ]
    table = doc.add_table(
        data=DoclingTableData(num_rows=5, num_cols=3, table_cells=cells), prov=prov(1, *MIDDLE)
    )
    caption = doc.add_text(
        label=DocItemLabel.CAPTION, text="Table 3. Electrical (continued)", prov=prov(1, *TOP)
    )
    table.captions.append(caption.get_ref())

    [element] = [e for e in translate(doc).elements if e.kind is ElementKind.TABLE]

    assert element.label == "Table 3"
    assert element.table is not None
    assert element.table.header_rows == (
        ("Parameter", "Limits", "Limits"),
        ("Parameter", "Min", "Max"),
    )
    assert element.table.rows == (
        ("VF", "0.6", "0.9"),
        ("Group", "a", "b"),
        ("Group", "c", "d"),  # the row-spanning cell is repeated
    )
    assert element.text.splitlines()[0].startswith("| Parameter")


def test_an_empty_table_keeps_its_place_without_a_grid() -> None:
    doc = new_doc(1)
    doc.add_table(
        data=DoclingTableData(num_rows=0, num_cols=0, table_cells=[]), prov=prov(1, *MIDDLE)
    )
    [element] = translate(doc).elements
    assert element.kind is ElementKind.TABLE and element.table is None and element.text == ""


def test_figures_gather_the_text_lines_inside_them_and_the_caption_label() -> None:
    doc = new_doc(1)
    picture = doc.add_picture(prov=prov(1, 60, 600, 540, 300))
    caption = doc.add_text(label=DocItemLabel.CAPTION, text="Fig. 7 Pinout", prov=prov(1, *LOW))
    picture.captions.append(caption.get_ref())
    cells = [
        PageCell(1, "VCC", 100, 500, 140, 480, "BOTTOMLEFT", from_ocr=False),
        PageCell(1, "GND", 100, 450, 140, 430, "BOTTOMLEFT", from_ocr=False),
        PageCell(1, "outside", 100, 100, 140, 80, "BOTTOMLEFT", from_ocr=False),
    ]

    figure = next(e for e in translate(doc, cells).elements if e.kind is ElementKind.FIGURE)

    assert figure.label == "Figure 7"
    assert figure.text == "VCC\nGND"  # reading order: top to bottom
    assert figure.source is ContentSource.TEXT_LAYER


def test_a_figure_without_text_is_still_an_element() -> None:
    doc = new_doc(1)
    doc.add_picture(prov=prov(1, 60, 600, 540, 300))
    [figure] = translate(doc).elements
    assert figure.kind is ElementKind.FIGURE and figure.text == "" and figure.label is None


def test_text_mostly_from_ocr_lines_is_marked_as_ocr() -> None:
    doc = new_doc(1)
    doc.add_text(label=DocItemLabel.TEXT, text="scanned", prov=prov(1, *MIDDLE))
    doc.add_text(label=DocItemLabel.TEXT, text="born digital", prov=prov(1, *LOW))
    cells = [
        PageCell(1, "scanned", 100, 440, 300, 410, "BOTTOMLEFT", from_ocr=True),
        PageCell(1, "born digital", 100, 190, 300, 160, "BOTTOMLEFT", from_ocr=False),
    ]

    sources = {e.text: e.source for e in translate(doc, cells).elements}

    assert sources == {"scanned": ContentSource.OCR, "born digital": ContentSource.TEXT_LAYER}


def test_top_left_cells_are_normalized_with_the_same_rules() -> None:
    doc = new_doc(1)
    doc.add_text(label=DocItemLabel.TEXT, text="ocr line", prov=prov(1, *MIDDLE))
    # The same region as MIDDLE, given with a top-left origin: y from 350 to 400.
    cells = [PageCell(1, "ocr line", 100, 360, 300, 390, "TOPLEFT", from_ocr=True)]
    [element] = translate(doc, cells).elements
    assert element.source is ContentSource.OCR


# ------------------------------------------------------------------ Symbol font


def sym(char: str, before: str, after: str) -> SymbolChar:
    return SymbolChar(1, char, before, after, 0, 0, 1, 1, "TOPLEFT")


def test_symbol_characters_are_found_by_their_neighbours_not_by_value() -> None:
    # The "m" of "Maximum" must stay; only the "m" before "A" is the Symbol character.
    assert fix_symbols("Maximum 0.1 mA", [sym("m", "0.1 ", "A")]) == "Maximum 0.1 \u00b5A"


def test_several_symbol_characters_are_placed_in_reading_order() -> None:
    text = "R = 10 W at 5 mA, q = 3"
    chars = [sym("W", "= 10 ", "at 5"), sym("m", "at 5 ", "A, q"), sym("q", "mA, ", "= 3")]
    assert fix_symbols(text, chars) == "R = 10 \u03a9 at 5 \u00b5A, \u03b8 = 3"


def test_a_symbol_character_that_cannot_be_placed_is_left_alone() -> None:
    assert fix_symbols("nothing here", [sym("W", "xx", "yy")]) == "nothing here"
    assert fix_symbols("", [sym("W", "", "")]) == ""
    assert fix_symbols("abc", []) == "abc"


def test_symbol_fix_is_applied_through_translate_using_the_element_box() -> None:
    doc = new_doc(1)
    doc.add_text(label=DocItemLabel.TEXT, text="IR 0.1 mA", prov=prov(1, *MIDDLE))
    inside = SymbolChar(1, "m", "0.1 ", "A", 100, 440, 110, 410, "BOTTOMLEFT")
    outside = SymbolChar(1, "m", "0.1 ", "A", 100, 100, 110, 80, "BOTTOMLEFT")

    assert translate(doc, symbols=[inside]).elements[0].text == "IR 0.1 \u00b5A"
    assert translate(doc, symbols=[outside]).elements[0].text == "IR 0.1 mA"
