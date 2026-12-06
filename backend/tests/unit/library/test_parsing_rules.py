"""Pure parsing rules on synthetic elements (no PDF, no Docling)."""

from __future__ import annotations

import pytest

from procurement_app.library.domain.models import Element, ElementKind, TableData
from procurement_app.library.domain.parsing import (
    attach_footnotes,
    drop_page_furniture,
    extract_metadata,
    keep_valid,
    merge_continued_tables,
    parse_notes,
    remap_symbol,
    strip_nul,
)
from procurement_app.shared.kernel import BBox, Provenance

BODY = (0.1, 0.3, 0.9, 0.4)
FOOTER = (0.1, 0.94, 0.9, 0.98)
HEADER = (0.1, 0.01, 0.9, 0.05)


def el(
    kind: ElementKind,
    text: str,
    page: int = 1,
    box: tuple[float, float, float, float] = BODY,
    **kwargs: object,
) -> Element:
    return Element(kind, text, (Provenance(page, BBox(*box)),), **kwargs)  # type: ignore[arg-type]


def table(
    rows: list[tuple[str, ...]],
    page: int = 1,
    header: tuple[str, ...] = ("Parameter", "Value"),
    label: str | None = "Table 3",
) -> Element:
    data = TableData((header,), tuple(rows))
    return el(ElementKind.TABLE, data.to_markdown(), page, table=data, label=label)


# ------------------------------------------------------------------ Symbol font


def test_symbol_letters_and_signs_are_decoded() -> None:
    assert remap_symbol("0.1 m") == "0.1 \u00b5"  # only the Symbol-font run is passed in
    assert remap_symbol("10 W") == "10 \u03a9"
    assert remap_symbol("q") == "\u03b8"
    assert remap_symbol("p") == "\u03c0"
    assert remap_symbol("\xb1 5 \xb0") == "\u00b1 5 \u00b0"


def test_symbol_private_use_codes_are_decoded_and_plain_text_is_kept() -> None:
    assert remap_symbol("\uf06d") == "\u00b5"  # U+F06D is Symbol code 0x6D, "m"
    assert remap_symbol("") == ""
    assert remap_symbol("123 . ,") == "123 . ,"
    assert remap_symbol("\u00b5\u03a9") == "\u00b5\u03a9"  # already correct Unicode


# ------------------------------------------------------------------ metadata


def test_metadata_is_read_from_title_and_footers() -> None:
    elements = [
        el(ElementKind.HEADING, "ESD5581 Low Capacitance ESD Protection", 1, (0.1, 0.05, 0.9, 0.1)),
        el(ElementKind.TEXT, "(c) Semiconductor Components - onsemi.com", 1, FOOTER),
        el(ElementKind.TEXT, "August 2018 - Rev. 6", 1, FOOTER),
        el(ElementKind.TEXT, "Publication Order Number: ESD5581/D", 1, FOOTER),
        el(ElementKind.TEXT, "August 2018 - Rev. 6", 2, FOOTER),
        el(ElementKind.TEXT, "Rev. 5 was the previous release", 3),
    ]

    meta = extract_metadata(elements)

    assert meta.manufacturer == "onsemi"
    assert meta.part_family == "ESD5581"
    assert meta.document_number == "ESD5581/D"
    assert meta.revision == "Rev. 6"  # the most repeated value wins over a one-off mention
    assert meta.published == "August 2018"


@pytest.mark.parametrize(
    ("text", "revision"),
    [
        ("Rev. 20-2", "Rev. 20-2"),
        ("Revision 4", "Rev. 4"),
        ("Rev 3", "Rev. 3"),
        ("Rev. 7 \u2013 3", "Rev. 7-3"),
    ],
)
def test_revision_forms_are_normalized(text: str, revision: str) -> None:
    assert extract_metadata([el(ElementKind.TEXT, text)]).revision == revision


@pytest.mark.parametrize(
    ("heading", "family"),
    [
        ("ESD5581 Low Capacitance ESD Protection", "ESD5581"),
        ("PDS3200-13 Schottky Rectifier", "PDS3200-13"),
        ("SIT7101AI-23 MEMS Oscillator", "SIT7101AI-23"),
    ],
)
def test_part_family_is_read_from_the_first_page_heading(heading: str, family: str) -> None:
    assert extract_metadata([el(ElementKind.HEADING, heading)]).part_family == family


def test_a_runaway_token_gives_no_part_family_and_ids_stay_short() -> None:
    assert extract_metadata([el(ElementKind.HEADING, "A" + "1" * 5000 + "a")]).part_family is None
    long_id = "AB" + "1" * 12 + "C" * 30  # longer than any real part number: not a family
    assert extract_metadata([el(ElementKind.HEADING, f"{long_id} Rectifier")]).part_family is None
    near_limit = "ABCDEF" + "1" * 12 + "C" * 24
    assert extract_metadata([el(ElementKind.HEADING, near_limit)]).part_family == near_limit


@pytest.mark.parametrize(
    "text",
    [
        "Document No ESD5581/D",
        "Document Number : ESD5581/D",
        "Doc # ESD5581/D",
        "Document No.:ESD5581/D",
    ],
)
def test_labelled_document_number_forms(text: str) -> None:
    assert extract_metadata([el(ElementKind.TEXT, text)]).document_number == "ESD5581/D"


def test_metadata_alternative_forms_and_absence() -> None:
    meta = extract_metadata(
        [
            el(ElementKind.TEXT, "DS12345 released 2019-04-02 by diodes.com"),
        ]
    )
    assert (meta.document_number, meta.published) == ("DS12345", "2019-04-02")
    assert meta.manufacturer == "Diodes Incorporated"
    assert extract_metadata([el(ElementKind.TEXT, "TXN4455/Z")]).document_number == "TXN4455/Z"

    empty = extract_metadata([])
    assert (empty.manufacturer, empty.part_family, empty.revision, empty.published) == (
        None,
        None,
        None,
        None,
    )
    assert extract_metadata([el(ElementKind.TEXT, "no facts here")]).revision is None


# ------------------------------------------------------------------ page furniture


def test_repeated_header_and_footer_text_is_dropped_but_body_text_stays() -> None:
    elements = []
    for page in (1, 2, 3, 4):
        elements.append(el(ElementKind.TEXT, f"www.onsemi.com {page}", page, FOOTER))
        elements.append(el(ElementKind.TEXT, "ESD5581 Datasheet", page, HEADER))
        elements.append(el(ElementKind.TEXT, f"body {page}", page))
    elements.append(el(ElementKind.TEXT, "Rev. 6", 1, FOOTER))  # appears once: kept

    kept = drop_page_furniture(elements, page_count=4)

    assert sorted(e.text for e in kept) == ["Rev. 6", "body 1", "body 2", "body 3", "body 4"]


def test_text_that_repeats_in_the_body_is_not_furniture() -> None:
    elements = [el(ElementKind.TEXT, "See Table 1", p) for p in (1, 2, 3)]
    assert drop_page_furniture(elements, 3) == elements


def test_parser_labelled_furniture_is_dropped_and_figures_in_the_band_stay() -> None:
    elements = [
        el(ElementKind.PAGE_FURNITURE, "logo", 1),
        el(ElementKind.FIGURE, "Figure 1", 1, FOOTER),
        el(ElementKind.FIGURE, "Figure 1", 2, FOOTER),
    ]
    assert [e.kind for e in drop_page_furniture(elements, 2)] == [
        ElementKind.FIGURE,
        ElementKind.FIGURE,
    ]


# ------------------------------------------------------------------ continued tables


def test_a_continued_table_becomes_one_element_on_both_pages() -> None:
    first = table([("VF", "0.7")], page=3)
    second = table([("IR", "1")], page=4)
    between = el(ElementKind.TEXT, "text", 4)

    merged = merge_continued_tables([first, between, second])

    assert [e.kind for e in merged] == [ElementKind.TABLE, ElementKind.TEXT]
    assert merged[0].table is not None
    assert merged[0].table.rows == (("VF", "0.7"), ("IR", "1"))
    assert [p.page for p in merged[0].provenance] == [3, 4]
    assert "IR" in merged[0].text and "VF" in merged[0].text


def test_unlabeled_repeat_with_the_same_header_continues_but_other_tables_do_not() -> None:
    a = table([("a", "1")], page=1, label=None)
    b = table([("b", "2")], page=2, label=None)
    assert len(merge_continued_tables([a, b])) == 1

    other_header = table([("c", "3")], page=2, header=("Pin", "Name"), label=None)
    assert len(merge_continued_tables([a, other_header])) == 2
    other_label = table([("c", "3")], page=2, label="Table 4")
    assert len(merge_continued_tables([table([("a", "1")], page=1), other_label])) == 2
    same_page = table([("c", "3")], page=1)
    assert len(merge_continued_tables([table([("a", "1")], page=1), same_page])) == 2
    gap = table([("c", "3")], page=3)
    assert len(merge_continued_tables([table([("a", "1")], page=1), gap])) == 2


def test_a_table_over_three_pages_is_one_element_and_a_grid_less_table_breaks_the_chain() -> None:
    parts = [table([(f"r{p}", str(p))], page=p) for p in (1, 2, 3)]

    [merged] = merge_continued_tables(parts)

    assert merged.table is not None
    assert merged.table.rows == (("r1", "1"), ("r2", "2"), ("r3", "3"))
    assert [p.page for p in merged.provenance] == [1, 2, 3]
    assert merged.label == "Table 3" and "r3" in merged.text

    image_table = el(ElementKind.TABLE, "image table", 2, label="Table 3")
    out = merge_continued_tables([parts[0], image_table, table([("x", "9")], page=3)])
    assert [len(e.provenance) for e in out] == [1, 1, 1]


def test_merging_keeps_row_notes_aligned() -> None:
    first = table([("a", "1"), ("b", "2")], page=1)
    assert first.table is not None
    first = Element(
        first.kind,
        first.text,
        first.provenance,
        label=first.label,
        table=first.table.with_notes((("n1",), ())),
    )
    merged = merge_continued_tables([first, table([("c", "3")], page=2)])
    assert merged[0].table is not None
    assert merged[0].table.row_notes == (("n1",), (), ())


# ------------------------------------------------------------------ footnotes


def test_parse_notes_forms() -> None:
    assert parse_notes("6. Mounted on FR-4. 7. At 25 C") == {6: "Mounted on FR-4.", 7: "At 25 C"}
    assert parse_notes("Note 6: Mounted on FR-4") == {6: "Mounted on FR-4"}
    assert parse_notes("1) first 2) second") == {1: "first", 2: "second"}
    assert parse_notes("3 apples were counted") == {}
    assert parse_notes("") == {}
    assert parse_notes("5. one 9. a stray number") == {5: "one 9. a stray number"}


def test_footnotes_are_attached_to_the_rows_that_cite_them() -> None:
    data = TableData(
        (("Parameter", "Typ"),),
        (("RthJA (Note 6)", "100"), ("RthJL 7", "20"), ("VF", "0.7"), ("IR (Note 6, 7)", "1")),
    )
    tbl = el(ElementKind.TABLE, data.to_markdown(), 2, table=data, label="Table 2")
    notes = el(ElementKind.FOOTNOTE, "6. Mounted on FR-4. 7. Measured at 25 C", 2)

    out = attach_footnotes([tbl, notes])

    assert out[1] == notes  # the footnote stays searchable
    assert out[0].table is not None
    assert out[0].table.row_notes == (
        ("Mounted on FR-4.",),
        ("Measured at 25 C",),
        (),
        ("Mounted on FR-4.", "Measured at 25 C"),
    )
    assert "Notes" in out[0].text and "Mounted on FR-4." in out[0].text


def test_footnotes_on_other_pages_or_unreferenced_leave_the_table_alone() -> None:
    data = TableData((("P", "V"),), (("VF (Note 6)", "1"),))
    tbl = el(ElementKind.TABLE, data.to_markdown(), 1, table=data)
    elsewhere = el(ElementKind.FOOTNOTE, "6. text", 5)
    assert attach_footnotes([tbl, elsewhere])[0] == tbl
    assert attach_footnotes([tbl]) == [tbl]
    unreferenced = el(ElementKind.FOOTNOTE, "9. text", 1)
    assert attach_footnotes([tbl, unreferenced])[0] == tbl
    no_grid = el(ElementKind.TABLE, "image table", 1)
    assert attach_footnotes([no_grid, el(ElementKind.FOOTNOTE, "6. t", 1)])[0] == no_grid


# ------------------------------------------------------------------ NUL, validity


def test_nul_characters_are_removed_everywhere_postgres_would_choke() -> None:
    data = TableData((("P\x00",),), (("a\x00b",),), (("n\x00",),))
    dirty = Element(
        ElementKind.TABLE,
        "x\x00y",
        (Provenance(1, BBox(0, 0, 1, 1)),),
        section_path=("S\x00",),
        label="T\x00",
        table=data,
    )

    [clean] = strip_nul([dirty])

    assert (clean.text, clean.label, clean.section_path) == ("xy", "T", ("S",))
    assert clean.table == TableData((("P",),), (("ab",),), (("n",),))
    plain = el(ElementKind.TEXT, "ok")
    assert strip_nul([plain]) == [plain]
    only_cell = el(ElementKind.TABLE, "t", table=TableData((), (("a\x00",),)))
    assert strip_nul([only_cell])[0].table == TableData((), (("a",),))
    only_heading = el(ElementKind.TEXT, "t", section_path=("S\x00",))
    assert strip_nul([only_heading])[0].section_path == ("S",)


def test_elements_without_provenance_or_outside_the_pages_are_dropped() -> None:
    good = el(ElementKind.TEXT, "good", 2)
    no_page = Element(ElementKind.TEXT, "none", ())
    too_far = el(ElementKind.TEXT, "far", 9)
    zero = el(ElementKind.TEXT, "zero", 1)
    object.__setattr__(zero.provenance[0], "page", 0)

    kept, dropped = keep_valid([good, no_page, too_far, zero], page_count=3)

    assert kept == [good] and dropped == 3


# ------------------------------------------------------------------ TableData


def test_table_markdown_shapes() -> None:
    assert TableData((), ()).to_markdown() == ""
    plain = TableData((("A", "B"),), (("1", "2"),))
    assert plain.to_markdown().splitlines() == ["| A | B |", "| --- | --- |", "| 1 | 2 |"]
    stacked = TableData((("Group", ""), ("A", "B")), (("1", "2"),))
    assert stacked.to_markdown().splitlines()[0] == "| Group A | B |"
    ragged = TableData((("A",),), (("1", "2"),))
    assert "| 1 | 2 |" in ragged.to_markdown()
    with_notes = TableData((("A",),), (("1",), ("2",)), (("x | y",), ()))
    lines = with_notes.to_markdown().splitlines()
    assert lines[0] == "| A | Notes |" and "x \\| y" in lines[2]
    with pytest.raises(ValueError, match="row_notes"):
        TableData((("A",),), (("1",),), ((), ()))
