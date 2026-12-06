"""Structure-aware chunking: tables, prose, figures, headers and size limits."""

from __future__ import annotations

import itertools
import logging
from collections.abc import Callable, Sequence
from uuid import UUID, uuid4

import pytest

from procurement_app.library.domain.chunking import chunk_elements, split_sentences
from procurement_app.library.domain.models import (
    Chunk,
    Element,
    ElementKind,
    FigureDescription,
    TableData,
)
from procurement_app.shared.kernel import BBox, ContentSource, Provenance

DOC = uuid4()
TITLE = "SiT7101"
SECTION = ("Electrical Characteristics",)


def prov(page: int = 1, y: float = 0.2) -> tuple[Provenance, ...]:
    return (Provenance(page, BBox(0.1, y, 0.9, y + 0.05)),)


def text(
    body: str,
    kind: ElementKind = ElementKind.TEXT,
    *,
    page: int = 1,
    section: tuple[str, ...] = SECTION,
    source: ContentSource = ContentSource.TEXT_LAYER,
    label: str | None = None,
) -> Element:
    return Element(kind, body, prov(page), section, label, source)


def heading(body: str, section: tuple[str, ...]) -> Element:
    return text(body, ElementKind.HEADING, section=section)


def table(
    rows: Sequence[tuple[str, ...]],
    *,
    header: tuple[str, ...] = ("Parameter", "Min", "Typ", "Max"),
    notes: tuple[tuple[str, ...], ...] = (),
    label: str | None = "Table 2",
    pages: tuple[int, ...] = (1,),
    section: tuple[str, ...] = SECTION,
) -> Element:
    grid = TableData((header,), tuple(rows), notes)
    return Element(
        ElementKind.TABLE,
        grid.to_markdown(),
        tuple(p for page in pages for p in prov(page)),
        section,
        label,
        table=grid,
    )


def run(elements: list[Element], **kwargs: object) -> list[Chunk]:
    return chunk_elements(DOC, TITLE, elements, **kwargs)  # type: ignore[arg-type]


def sequential_ids() -> Callable[[], UUID]:
    counter = itertools.count(1)
    return lambda: UUID(int=next(counter))


# ---------------------------------------------------------------- tables

GROUPED_ROWS = [
    ("Holdover", "Holdover", "Holdover", "Holdover"),
    ("Frequency drift", "-", "5", "10"),
    ("Aging", "-", "1", "3"),
    ("Hold time", "1", "-", "-"),
    ("Normal", "Normal", "Normal", "Normal"),
    ("Frequency stability", "-", "-", "50"),
    ("Supply current", "-", "4", "6"),
]


def test_a_table_is_split_by_group_and_repeats_header_and_group_row() -> None:
    chunks = run([table(GROUPED_ROWS)])

    assert [c.kind for c in chunks] == [ElementKind.TABLE, ElementKind.TABLE]
    holdover, normal = chunks
    for chunk, group in ((holdover, "Holdover"), (normal, "Normal")):
        lines = chunk.text.splitlines()
        assert lines[0] == "| Parameter | Min | Typ | Max |"  # header repeated
        assert lines[2].startswith(f"| {group} |")  # the active group row
        assert chunk.embed_text.startswith(f"{TITLE} | Electrical Characteristics | Table 2 | ")
        assert chunk.embed_text.splitlines()[0].endswith(f"| {group}")
    assert "Aging" in holdover.text and "Aging" not in normal.text
    assert "Supply current" in normal.text and "Supply current" not in holdover.text


def test_long_tables_split_into_chunks_without_repeating_data_rows() -> None:
    rows = [("Holdover",) * 4] + [(f"Row {i:03d}", "1", "2", "3") for i in range(40)]
    chunks = run([table(rows)], max_chars=400, overlap_chars=50)

    assert len(chunks) > 3
    seen: list[str] = []
    for chunk in chunks:
        assert len(chunk.embed_text) <= 400
        lines = chunk.text.splitlines()
        assert lines[0] == "| Parameter | Min | Typ | Max |" and lines[2].startswith("| Holdover |")
        seen += [ln for ln in lines if ln.startswith("| Row ")]
    assert seen == [f"| Row {i:03d} | 1 | 2 | 3 |" for i in range(40)]  # each once, in order


def test_a_group_row_in_the_first_column_only_is_a_banner() -> None:
    rows = [
        ("Output", "", "", ""),
        ("Vol", "", "", "0.4"),
        ("Voh", "2.4", "", ""),
    ]
    chunks = run([table(rows)])
    assert len(chunks) == 1
    assert chunks[0].text.splitlines()[2].startswith("| Output |")
    assert "Vol" in chunks[0].text and "Voh" in chunks[0].text


def test_a_table_without_groups_has_no_group_segment_in_its_header() -> None:
    (chunk,) = run([table([("Vdd", "1.62", "1.8", "1.98"), ("Idd", "-", "4", "6")])])
    assert chunk.embed_text.splitlines()[0] == f"{TITLE} | Electrical Characteristics | Table 2"
    assert chunk.text.count("\n") == 3  # header, separator, two rows -> 4 lines


def test_a_table_that_continues_on_the_next_page_keeps_both_pages_in_every_chunk() -> None:
    merged = table(GROUPED_ROWS, pages=(3, 4))
    chunks = run([merged])
    assert len(chunks) == 2
    for chunk in chunks:
        assert {p.page for p in chunk.provenance} == {3, 4}


def test_row_notes_stay_with_their_row_and_a_notes_column_appears_only_when_needed() -> None:
    rows = [("Holdover",) * 4, ("Aging", "-", "1", "3"), ("Normal",) * 4, ("Idd", "-", "4", "6")]
    notes = ((), ("Measured at 25 C",), (), ())
    holdover, normal = run([table(rows, notes=notes)])
    assert "Notes" in holdover.text and "Measured at 25 C" in holdover.text
    assert "Notes" not in normal.text


def test_a_single_row_longer_than_max_chars_is_kept_whole_and_warned(
    caplog: pytest.LogCaptureFixture,
) -> None:
    huge = "x " * 400
    rows = [("Short", "1", "2", "3"), ("Huge", huge.strip(), "2", "3"), ("Tail", "1", "2", "3")]
    with caplog.at_level(logging.WARNING):
        chunks = run([table(rows)], max_chars=300, overlap_chars=20)

    oversize = [c for c in chunks if len(c.embed_text) > 300]
    assert len(oversize) == 1 and huge.strip() in oversize[0].text
    assert any("does not fit" in r.message for r in caplog.records)
    assert "x x x" not in caplog.text  # row content stays out of the log


def test_a_table_without_a_grid_is_split_by_lines() -> None:
    lines = "\n".join(f"| row {i} | {'v' * 30} |" for i in range(30))
    element = Element(ElementKind.TABLE, lines, prov(), SECTION, "Table 9")
    chunks = run([element], max_chars=300, overlap_chars=20)
    assert len(chunks) > 1
    assert all(len(c.embed_text) <= 300 and c.kind is ElementKind.TABLE for c in chunks)
    assert "\n".join(c.text for c in chunks) == lines


def test_a_table_of_only_banner_rows_falls_back_to_its_text() -> None:
    element = table([("Holdover",) * 4])
    (chunk,) = run([element])
    assert "Holdover" in chunk.text


def test_the_caption_above_a_table_is_part_of_each_of_its_chunks() -> None:
    caption = text("Table 2. Electrical Characteristics", ElementKind.CAPTION, page=3)
    chunks = run([caption, table(GROUPED_ROWS, pages=(4,))])

    assert len(chunks) == 2 and all(c.kind is ElementKind.TABLE for c in chunks)
    for chunk in chunks:
        assert chunk.text.startswith("Table 2. Electrical Characteristics\n| Parameter")
        assert {p.page for p in chunk.provenance} == {3, 4}


def test_a_caption_without_a_neighbouring_table_or_figure_is_prose() -> None:
    elements = [text("Intro sentence."), text("Table 7. Orphan", ElementKind.CAPTION)]
    (chunk,) = run(elements)
    assert "Table 7. Orphan" in chunk.text and chunk.kind is ElementKind.TEXT


def test_captions_pair_by_label_and_never_across_sections() -> None:
    fig = Element(ElementKind.FIGURE, "", prov(1), SECTION, "Figure 1")
    tab = table([("Vdd", "1", "2", "3")], label="Table 1")
    caption = text("Figure 1. Pinout", ElementKind.CAPTION)
    elsewhere = text("Table 5. Other section", ElementKind.CAPTION, section=("Other",))
    chunks = run([tab, caption, fig, elsewhere])

    by_kind = {c.kind: c for c in chunks}
    assert "Figure 1. Pinout" in by_kind[ElementKind.FIGURE].text
    assert "Pinout" not in by_kind[ElementKind.TABLE].text
    assert any("Table 5. Other section" in c.text for c in chunks)  # kept as prose


# ---------------------------------------------------------------- prose


def sentences(prefix: str, count: int, size: int = 40) -> str:
    return " ".join(f"{prefix}{i:02d} {'w' * size}." for i in range(count))


def test_prose_chunks_overlap_by_whole_sentences_up_to_the_overlap_budget() -> None:
    chunks = run([text(sentences("S", 12))], max_chars=400, overlap_chars=100)

    assert len(chunks) > 1
    for before, after in itertools.pairwise(chunks):
        shared = [s for s in split_sentences(before.text) if s in split_sentences(after.text)]
        assert shared, "consecutive chunks share trailing sentences"
        assert len(" ".join(shared)) <= 100
        assert after.text.startswith(shared[0])
        assert before.text.endswith(shared[-1])
    covered = {s for c in chunks for s in split_sentences(c.text)}
    assert covered == set(split_sentences(sentences("S", 12)))


def test_zero_overlap_means_no_repeated_sentences() -> None:
    chunks = run([text(sentences("S", 12))], max_chars=400, overlap_chars=0)
    flat = [s for c in chunks for s in split_sentences(c.text)]
    assert len(flat) == len(set(flat)) == 12


def test_overlap_never_leaves_no_room_for_the_next_sentence() -> None:
    chunks = run([text(sentences("S", 6, size=150))], max_chars=400, overlap_chars=190)
    assert all(len(c.embed_text) <= 400 for c in chunks)
    flat = [s for c in chunks for s in split_sentences(c.text)]
    assert {s.split()[0] for s in flat} == {f"S{i:02d}" for i in range(6)}


def test_headings_are_boundaries_and_never_chunks_and_nothing_crosses_a_section() -> None:
    a, b = ("Features",), ("Pinout",)
    elements = [
        heading("Features", a),
        text("Low power.", section=a),
        text("Small size.", section=a),
        heading("Pinout", b),
        text("Pin 1 is VDD.", section=b),
    ]
    chunks = run(elements)

    assert [c.text for c in chunks] == ["Low power.\nSmall size.", "Pin 1 is VDD."]
    assert [c.section_path for c in chunks] == [a, b]
    assert all(c.kind is ElementKind.TEXT for c in chunks)


def test_a_heading_closes_the_chunk_even_inside_one_section() -> None:
    elements = [text("Before."), heading("Sub", SECTION), text("After.")]
    assert [c.text for c in run(elements)] == ["Before.", "After."]


def test_a_change_of_content_source_closes_the_chunk() -> None:
    elements = [text("Printed."), text("Scanned.", source=ContentSource.OCR)]
    chunks = run(elements)
    assert [c.source for c in chunks] == [ContentSource.TEXT_LAYER, ContentSource.OCR]


def test_page_furniture_is_ignored() -> None:
    elements = [text("Body."), text("Page 3", ElementKind.PAGE_FURNITURE), text("More.")]
    (chunk,) = run(elements)
    assert chunk.text == "Body.\nMore." and "Page 3" not in chunk.embed_text


def test_a_chunk_of_one_element_kind_keeps_it_and_provenance_spans_its_pages() -> None:
    items = [
        text("- first", ElementKind.LIST_ITEM, page=1),
        text("- second", ElementKind.LIST_ITEM, page=2),
    ]
    (chunk,) = run(items)
    assert chunk.kind is ElementKind.LIST_ITEM
    assert [p.page for p in chunk.provenance] == [1, 2]


def test_an_oversized_sentence_is_split_within_the_budget() -> None:
    long_sentence = " ".join(f"word{i}" for i in range(400)) + "."
    giant_token = "Z" * 1500
    chunks = run([text(long_sentence), text(giant_token)], max_chars=300, overlap_chars=30)
    assert len(chunks) > 5
    assert all(len(c.embed_text) <= 300 for c in chunks)
    assert "".join(c.text for c in chunks).count("Z") == 1500


def test_sentence_splitting_keeps_abbreviations_and_decimals_together() -> None:
    parts = split_sentences("See Fig. 3 for Rev. 6 data. Vdd is 1.8 V. Done!\nNext line")
    assert parts == ["See Fig. 3 for Rev. 6 data.", "Vdd is 1.8 V.", "Done!", "Next line"]
    assert split_sentences("   ") == []


# ---------------------------------------------------------------- figures


def test_a_figure_gives_a_caption_chunk_and_a_vision_model_chunk() -> None:
    fig = Element(ElementKind.FIGURE, "", prov(2), SECTION, "Figure 7")
    caption = text("Figure 7. Pinout, bottom view", ElementKind.CAPTION, page=2)
    description = FigureDescription("Pinout of the 6-pin package", "VDD CLK GND", "| Pin | Name |")
    chunks = run([fig, caption], figure_descriptions={0: description})

    caption_chunk, vision = chunks
    assert caption_chunk.kind is vision.kind is ElementKind.FIGURE
    assert caption_chunk.source is ContentSource.TEXT_LAYER and "Pinout, bottom view" in (
        caption_chunk.text
    )
    assert vision.source is ContentSource.VISION_MODEL
    assert vision.text.startswith("Figure 7: Pinout of the 6-pin package")
    assert "Text in figure: VDD CLK GND" in vision.text and "approximate" in vision.text
    assert vision.embed_text.startswith(f"{TITLE} | Electrical Characteristics | Figure 7\n")


def test_a_figure_with_nothing_to_index_gives_no_chunk() -> None:
    assert run([Element(ElementKind.FIGURE, "", prov(), SECTION)]) == []


def test_a_figure_with_a_description_but_no_caption_still_gets_a_vision_chunk() -> None:
    fig = Element(ElementKind.FIGURE, "", prov(), SECTION)
    (chunk,) = run([fig], figure_descriptions={0: FigureDescription("A curve", "")})
    assert chunk.source is ContentSource.VISION_MODEL and chunk.text == "A curve"


def test_a_long_figure_description_is_split_within_the_budget() -> None:
    fig = Element(ElementKind.FIGURE, "", prov(), SECTION, "Figure 2")
    description = FigureDescription("Curve. " * 5, "label " * 200)
    chunks = run([fig], figure_descriptions={0: description}, max_chars=300, overlap_chars=20)
    assert len(chunks) > 1 and all(len(c.embed_text) <= 300 for c in chunks)
    assert all(c.source is ContentSource.VISION_MODEL for c in chunks)


# ---------------------------------------------------------------- headers and ids


def test_embed_text_has_a_header_and_text_does_not() -> None:
    (chunk,) = run([text("Vdd is 1.8 V.")])
    assert chunk.embed_text == f"{TITLE} | Electrical Characteristics\nVdd is 1.8 V."
    assert chunk.text == "Vdd is 1.8 V."


def test_empty_header_parts_are_omitted_cleanly() -> None:
    bare = chunk_elements(DOC, "", [text("Alone.", section=())])
    assert bare[0].embed_text == "Alone."
    nested = chunk_elements(DOC, "T", [text("x.", section=("A", "B"))])
    assert nested[0].embed_text == "T | A > B\nx."
    untitled = chunk_elements(DOC, "  ", [text("x.", section=("A",))])
    assert untitled[0].embed_text == "A\nx."


def test_a_very_long_section_path_cannot_starve_the_text() -> None:
    section = tuple("Section " + "x" * 80 for _ in range(10))
    chunks = run([text(sentences("S", 8), section=section)], max_chars=300, overlap_chars=0)
    assert all(len(c.embed_text) <= 300 for c in chunks)
    assert chunks[0].embed_text.startswith(TITLE)


def test_ordinals_are_contiguous_and_ids_come_from_the_factory() -> None:
    elements = [
        text("One."),
        heading("Next", ("Other",)),
        text("Two.", section=("Other",)),
        table(GROUPED_ROWS),
    ]
    chunks = run(elements, new_id=sequential_ids())
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    assert [c.id for c in chunks] == [UUID(int=i) for i in range(1, len(chunks) + 1)]
    assert all(c.document_id == DOC for c in chunks)


def test_no_elements_give_no_chunks() -> None:
    assert run([]) == []


@pytest.mark.parametrize(("max_chars", "overlap"), [(5, 0), (400, -1)])
def test_invalid_sizes_are_rejected(max_chars: int, overlap: int) -> None:
    with pytest.raises(ValueError, match="must be"):
        run([text("x.")], max_chars=max_chars, overlap_chars=overlap)
