"""Pure rules that turn raw parser output into the elements Library stores.

No I/O and no parser library: the Docling adapter produces elements, ingestion runs these
functions on them in a fixed order (metadata, furniture, merge, footnotes, validity).
The rules are heuristics tuned on a few datasheets; each one has unit tests on synthetic
elements so a change that breaks it is caught without opening a real PDF.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import replace

from procurement_app.library.domain.models import (
    DocumentMetadata,
    Element,
    ElementKind,
    TableData,
)

# ---------------------------------------------------------------- Symbol-font remapping

# Adobe Symbol encoding: a Symbol-font run is stored as Latin letters whose glyphs are
# Greek letters, so extraction yields "0.1 mA" for "0.1 µA". The mapping is applied only to
# text that comes from a font whose name contains "Symbol" (a literal "W" in Arial stays).
# Symbol's "m" is the micro sign; U+00B5 (not the Greek small mu U+03BC) is used, as in
# the datasheets. Compare after NFKC normalization to treat the two as equal.
_SYMBOL_LETTERS = {
    **dict(
        zip(
            "ABCDEFGHIKLMNOPQRSTUWXYZ",
            "ΑΒΧΔΕΦΓΗΙΚΛΜΝΟΠΘΡΣΤΥΩΞΨΖ",
            strict=True,
        )
    ),
    **dict(
        zip(
            "abcdefghijklmnopqrstuvwxyz",
            "αβχδεφγηιϕκλ\u00b5νοπθρστυϖωξψζ",  # noqa: RUF001
            strict=True,
        )
    ),
}
_SYMBOL_SIGNS = {
    "\xb0": "°",
    "\xb1": "±",
    "\xb4": "\u00d7",
    "\xb8": "÷",
    "\xa3": "≤",
    "\xb3": "≥",
    "\xb9": "≠",
    "\xbb": "≈",
    "\xa5": "∞",
}
_SYMBOL_MAP = {**_SYMBOL_LETTERS, **_SYMBOL_SIGNS}
_PRIVATE_USE_BASE = 0xF000  # some extractors report Symbol codes as U+F0xx


def remap_symbol(text: str) -> str:
    """Decode text typeset in the Adobe Symbol font (m -> µ, W -> Ω, q -> θ, p -> π, ...).

    Characters outside the table (digits, spaces, punctuation, already-correct Unicode)
    are kept as they are.
    """
    out = []
    for ch in text:
        if _PRIVATE_USE_BASE + 0x20 <= ord(ch) <= _PRIVATE_USE_BASE + 0xFF:
            ch = chr(ord(ch) - _PRIVATE_USE_BASE)
        out.append(_SYMBOL_MAP.get(ch, ch))
    return "".join(out)


# ---------------------------------------------------------------- metadata

# The text comes from an untrusted PDF and the worker runs these with no time limit: no two
# adjacent repeats may match the same characters, and repeats inside an ID are bounded, so
# every pattern stays linear in the length of the text.
_REVISION = re.compile(r"\bRev(?:ision)?\.?\s*(\d{1,3}(?:\s*[-\u2010-\u2015\u2212.]\s*\d{1,3})?)\b")
_DOC_NUMBER_LABELLED = re.compile(
    r"(?:Publication Order Number|Document (?:No\.?|Number)|Doc(?:ument)?\.? ?#)\s*(?::\s*)?"
    r"([A-Z]{2,6}\d{3,6}(?:/[A-Z])?)"
)
_DOC_NUMBER_SLASH = re.compile(r"\b([A-Z]{2,6}\d{3,6}/[A-Z])\b")
_DOC_NUMBER_DS = re.compile(r"\b(DS\d{4,6})\b")
_MONTHS = (
    "January|February|March|April|May|June|July|August|September|October|November|December|"
    "Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
)
_DATE_MONTH_YEAR = re.compile(rf"\b({_MONTHS})\.?,?\s+(\d{{4}})\b")
_DATE_ISO = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_PART_FAMILY = re.compile(r"\b([A-Z]{1,6}\d{3,12}[A-Z0-9-]{0,24})\b")
_MANUFACTURER_BY_DOMAIN = {
    "onsemi.com": "onsemi",
    "diodes.com": "Diodes Incorporated",
    "sitime.com": "SiTime",
}


def _normalize_revision(raw: str) -> str:
    number = re.sub(r"\s*[-\u2010-\u2015\u2212]\s*", "-", raw.strip())
    return f"Rev. {number}"


def _most_common(values: list[str]) -> str | None:
    if not values:
        return None
    counts = Counter(values)
    best = max(counts.values())
    return next(v for v in values if counts[v] == best)  # earliest among the most frequent


def extract_metadata(elements: tuple[Element, ...] | list[Element]) -> DocumentMetadata:
    """Revision, document number, date, part family and manufacturer from the elements.

    Must run before page furniture is dropped: revision, date and document number usually
    sit in the footer. Values that appear on several pages win over a one-off mention.
    """
    texts = [e.text for e in elements if e.text]
    joined = "\n".join(texts)

    revisions = [_normalize_revision(m.group(1)) for t in texts for m in _REVISION.finditer(t)]
    numbers = (
        [m.group(1) for t in texts for m in _DOC_NUMBER_LABELLED.finditer(t)]
        or [m.group(1) for t in texts for m in _DOC_NUMBER_SLASH.finditer(t)]
        or [m.group(1) for t in texts for m in _DOC_NUMBER_DS.finditer(t)]
    )
    dates = [
        f"{m.group(1).rstrip('.')} {m.group(2)}"
        for t in texts
        for m in _DATE_MONTH_YEAR.finditer(t)
    ]
    dates += [m.group(1) for t in texts for m in _DATE_ISO.finditer(t)]

    headings = [e for e in elements if e.kind is ElementKind.HEADING and e.provenance]
    first_page = min((e.provenance[0].page for e in headings), default=None)
    families = [
        m.group(1)
        for e in headings
        if e.provenance[0].page == first_page
        for m in _PART_FAMILY.finditer(e.text)
    ]

    lowered = joined.lower()
    manufacturer = next(
        (name for domain, name in _MANUFACTURER_BY_DOMAIN.items() if domain in lowered), None
    )
    return DocumentMetadata(
        manufacturer=manufacturer,
        part_family=families[0] if families else None,
        document_number=_most_common(numbers),
        revision=_most_common(revisions),
        published=_most_common(dates),
    )


# ---------------------------------------------------------------- page furniture

_BAND = 0.08  # share of the page height treated as header/footer band
_FURNITURE_CANDIDATES = frozenset({ElementKind.TEXT, ElementKind.HEADING, ElementKind.LIST_ITEM})


def _furniture_key(text: str) -> str:
    """Page numbers and dates differ per page; digits are folded so repeats still match."""
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", text.lower())).strip()


def _in_band(element: Element) -> bool:
    box = element.provenance[0].bbox
    return box.y1 <= _BAND or box.y0 >= 1 - _BAND


def drop_page_furniture(elements: list[Element], page_count: int) -> list[Element]:
    """Remove running headers and footers.

    Drops elements the parser labelled `page_furniture`, plus text that sits in the top or
    bottom 8% of the page and repeats (digits ignored) on at least half of the pages.
    """
    pages_by_key: dict[str, set[int]] = {}
    for e in elements:
        if e.kind in _FURNITURE_CANDIDATES and e.provenance and _in_band(e):
            pages_by_key.setdefault(_furniture_key(e.text), set()).add(e.provenance[0].page)
    needed = max(2, math.ceil(page_count / 2))
    repeated = {k for k, pages in pages_by_key.items() if k and len(pages) >= needed}

    def keep(e: Element) -> bool:
        if e.kind is ElementKind.PAGE_FURNITURE:
            return False
        is_candidate = e.kind in _FURNITURE_CANDIDATES and e.provenance and _in_band(e)
        return not (is_candidate and _furniture_key(e.text) in repeated)

    return [e for e in elements if keep(e)]


# ---------------------------------------------------------------- continued tables


def _last_page(e: Element) -> int:
    return e.provenance[-1].page


def _continues(parts: list[Element], current: Element) -> bool:
    """Whether `current` continues the table made of `parts` (its first part sets the
    label and header, its last part the page)."""
    first = parts[0]
    if first.table is None or current.table is None:
        return False
    if current.provenance[0].page != _last_page(parts[-1]) + 1:
        return False
    if first.table.header_rows != current.table.header_rows:
        return False
    if current.label is not None:
        return current.label == first.label
    return bool(current.table.header_rows)  # unlabeled repeat with the same header


def merge_continued_tables(elements: list[Element]) -> list[Element]:
    """One element for a table that continues on the next page.

    A table continues when it sits on the next page and has the same label (the parser
    strips a "(continued)" suffix, so the caption of the second part matches the first), or
    has no label but repeats the same non-empty header. The merged element has provenance
    on both pages, and the rows of both parts.

    One pass: the parts of each table are collected first and joined once, so the time
    grows linearly with the number of elements and rows.
    """
    groups: list[list[Element]] = []
    last_table: list[Element] | None = None  # the parts of the most recent table
    for element in elements:
        if element.kind is not ElementKind.TABLE:
            groups.append([element])
        elif last_table is not None and _continues(last_table, element):
            last_table.append(element)
        else:
            last_table = [element]
            groups.append(last_table)
    return [_join_parts(group) for group in groups]


def _join_parts(parts: list[Element]) -> Element:
    first = parts[0]
    if len(parts) == 1:
        return first
    tables = [p.table for p in parts if p.table is not None]  # every part has a grid
    has_notes = any(t.row_notes for t in tables)
    table = TableData(
        tables[0].header_rows,
        tuple(row for t in tables for row in t.rows),
        tuple(t.notes_for(i) for t in tables for i in range(len(t.rows))) if has_notes else (),
    )
    return replace(
        first,
        table=table,
        text=table.to_markdown(),
        provenance=tuple(p for part in parts for p in part.provenance),
    )


# ---------------------------------------------------------------- footnotes

_NOTE_MARKER = re.compile(r"(?:^|(?<=\s))\(?(\d{1,2})[).]\s+(?=\S)")
_NOTE_LABEL = re.compile(r"^\s*Notes?\s+(\d{1,2})\s*[:.)-]\s*(.+)$", re.IGNORECASE | re.DOTALL)
_ROW_NOTE_REF = re.compile(r"\(\s*Notes?\s+(\d{1,2}(?:\s*[,&/]\s*\d{1,2})*)\s*\)", re.IGNORECASE)
_TRAILING_NOTE = re.compile(r"(?<=[A-Za-zµΩθ\)])\s?(\d)$")


def parse_notes(text: str) -> dict[int, str]:
    """Footnote number -> text from a footnote block like "6. Mounted on FR-4. 7. At 25 C".

    Handles one note per element, several notes in one element (numbers must count up by
    one), and the `Note 6: ...` form.
    """
    labelled = _NOTE_LABEL.match(text)
    if labelled:
        return {int(labelled.group(1)): labelled.group(2).strip()}
    notes: dict[int, str] = {}
    expected: int | None = None
    starts: list[tuple[int, int, int]] = []  # (number, marker start, text start)
    for m in _NOTE_MARKER.finditer(text):
        number = int(m.group(1))
        if expected is None or number == expected:
            starts.append((number, m.start(), m.end()))
            expected = number + 1
    for i, (number, _, begin) in enumerate(starts):
        end = starts[i + 1][1] if i + 1 < len(starts) else len(text)
        body = text[begin:end].strip()
        if body:
            notes[number] = body
    return notes


def _referenced_notes(row: tuple[str, ...]) -> list[int]:
    numbers: list[int] = []
    for cell in row:
        for m in _ROW_NOTE_REF.finditer(cell):
            numbers += [int(n) for n in re.split(r"\D+", m.group(1)) if n]
    if not numbers and row:
        trailing = _TRAILING_NOTE.search(row[0])
        if trailing:
            numbers.append(int(trailing.group(1)))
    return numbers


def attach_footnotes(elements: list[Element]) -> list[Element]:
    """Put the text of each referenced footnote on the table rows that cite it.

    A row cites a note with `(Note 6)` anywhere, or with a trailing digit on its first
    cell ("RθJA 6"). Only footnotes on the table's own pages count. Footnote elements stay
    in the list (they are still searchable text); the table gains `row_notes` and its
    markdown gets a `Notes` column.
    """
    notes_by_page: dict[int, dict[int, str]] = {}
    for e in elements:
        if e.kind is ElementKind.FOOTNOTE and e.provenance:
            notes_by_page.setdefault(e.provenance[0].page, {}).update(parse_notes(e.text))
    if not notes_by_page:
        return elements

    out: list[Element] = []
    for e in elements:
        if e.kind is not ElementKind.TABLE or e.table is None:
            out.append(e)
            continue
        available: dict[int, str] = {}
        for p in dict.fromkeys(pv.page for pv in e.provenance):
            available.update(notes_by_page.get(p, {}))
        row_notes = tuple(
            tuple(available[n] for n in dict.fromkeys(_referenced_notes(row)) if n in available)
            for row in e.table.rows
        )
        if not any(row_notes):
            out.append(e)
            continue
        table = e.table.with_notes(row_notes)
        out.append(replace(e, table=table, text=table.to_markdown()))
    return out


# ---------------------------------------------------------------- NUL characters


def _no_nul(text: str) -> str:
    return text.replace("\x00", "")


def _has_nul(e: Element) -> bool:
    if "\x00" in e.text or "\x00" in (e.label or "") or any("\x00" in s for s in e.section_path):
        return True
    t = e.table
    grids = (t.header_rows, t.rows, t.row_notes) if t is not None else ()
    return any("\x00" in cell for grid in grids for row in grid for cell in row)


def strip_nul(elements: list[Element]) -> list[Element]:
    """Remove NUL characters, which Postgres text and jsonb cannot store.

    A broken font can make a PDF text layer contain U+0000; without this the whole
    document would fail at the store step. Elements without NUL are kept as they are.
    """
    out: list[Element] = []
    for e in elements:
        if not _has_nul(e):
            out.append(e)
            continue
        table = e.table
        if table is not None:

            def clean(grid: tuple[tuple[str, ...], ...]) -> tuple[tuple[str, ...], ...]:
                return tuple(tuple(_no_nul(cell) for cell in row) for row in grid)

            table = TableData(clean(table.header_rows), clean(table.rows), clean(table.row_notes))
        out.append(
            replace(
                e,
                text=_no_nul(e.text),
                label=_no_nul(e.label) if e.label is not None else None,
                section_path=tuple(_no_nul(part) for part in e.section_path),
                table=table,
            )
        )
    return out


# ---------------------------------------------------------------- validity


def keep_valid(elements: list[Element], page_count: int) -> tuple[list[Element], int]:
    """Drop elements with no provenance or a page outside 1..page_count.

    Returns the kept elements and how many were dropped (the caller logs the count).
    """
    kept = [
        e for e in elements if e.provenance and all(1 <= p.page <= page_count for p in e.provenance)
    ]
    return kept, len(elements) - len(kept)
