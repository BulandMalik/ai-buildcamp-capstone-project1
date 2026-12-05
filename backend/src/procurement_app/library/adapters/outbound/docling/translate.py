"""Docling's `DoclingDocument` to the app's `Element`s. Needs `docling-core` only.

This is where the logic of the parser adapter lives, so it is unit-tested with documents
built in code. `converter.py` (the only module that runs Docling itself) stays a thin
shell that feeds this module.

What it does, per element: labels to `ElementKind`, section path from heading levels, boxes
to normalized `BBox` (via `geometry`), tables to an expanded grid (a cell that spans rows or
columns is repeated), `source=ocr` when most of the text lines under the element come from
OCR, and the Adobe Symbol fix (m to µ, W to Ω, ...) for characters whose font is Symbol.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass

from docling_core.types.doc import (
    BoundingBox,
    DocItemLabel,
    DoclingDocument,
    PictureItem,
    ProvenanceItem,
    SectionHeaderItem,
    TableItem,
    TextItem,
    TitleItem,
)
from docling_core.types.doc.document import ContentLayer

from procurement_app.library.adapters.outbound.docling.geometry import to_bbox
from procurement_app.library.domain.models import Element, ElementKind, TableData
from procurement_app.library.domain.parsing import remap_symbol
from procurement_app.shared.kernel import BBox, ContentSource, Provenance

logger = logging.getLogger(__name__)

_LAYERS = {ContentLayer.BODY, ContentLayer.FURNITURE}  # furniture is kept for the metadata
_TEXT_KINDS: dict[DocItemLabel, ElementKind] = {
    DocItemLabel.TEXT: ElementKind.TEXT,
    DocItemLabel.PARAGRAPH: ElementKind.TEXT,
    DocItemLabel.LIST_ITEM: ElementKind.LIST_ITEM,
    DocItemLabel.CAPTION: ElementKind.CAPTION,
    DocItemLabel.FORMULA: ElementKind.FORMULA,
    DocItemLabel.FOOTNOTE: ElementKind.FOOTNOTE,
    DocItemLabel.PAGE_HEADER: ElementKind.PAGE_FURNITURE,
    DocItemLabel.PAGE_FOOTER: ElementKind.PAGE_FURNITURE,
}
_LABEL = re.compile(r"^\s*(table|figure|fig\.?)\s*(\d+[A-Za-z]?)", re.IGNORECASE)
_INSIDE_TOLERANCE = 0.002  # normalized units: a cell centre this far outside still counts
_CONTEXT_STEPS = (4, 2, 1)  # characters of context tried on each side of a Symbol character


@dataclass(frozen=True, slots=True)
class PageCell:
    """A text line of the parsed page (text layer or OCR), in the parser's coordinates."""

    page: int
    text: str
    left: float
    top: float
    right: float
    bottom: float
    origin: str  # "BOTTOMLEFT" | "TOPLEFT"
    from_ocr: bool


@dataclass(frozen=True, slots=True)
class SymbolChar:
    """One character typeset in a Symbol font, with the text-layer characters around it.

    `char` is what extraction produced (a Latin letter such as "m"); `before` and `after`
    are neighbouring characters, used to find that exact character in the element text.
    """

    page: int
    char: str
    before: str
    after: str
    left: float
    top: float
    right: float
    bottom: float
    origin: str


@dataclass(frozen=True, slots=True)
class SectionState:
    """Heading context carried from one batch of pages to the next."""

    path: tuple[str, ...] = ()
    has_title: bool = False


@dataclass(frozen=True, slots=True)
class Translation:
    elements: list[Element]
    state: SectionState
    skipped: int  # items without a usable page box (dropped)


def label_of(caption: str | None) -> str | None:
    """ "Table 2. Foo (continued)" -> "Table 2"; "Fig. 7" -> "Figure 7"."""
    match = _LABEL.match(caption or "")
    if not match:
        return None
    word = "Table" if match.group(1).lower() == "table" else "Figure"
    return f"{word} {match.group(2)}"


def squash(text: str) -> str:
    return "".join(text.split())


def fix_symbols(text: str, chars: Sequence[SymbolChar]) -> str:
    """Replace each Symbol-font character in `text` by its decoded form.

    The character is located by its neighbours (whitespace ignored), so the "m" of a Symbol
    "mA" is found, not the "m" of "Maximum". Characters are placed in reading order, each
    after the previous one; a character that cannot be placed is left alone.
    """
    if not chars or not text:
        return text
    positions = [i for i, ch in enumerate(text) if not ch.isspace()]
    compact = "".join(text[i] for i in positions)
    out = list(text)
    cursor = 0
    for symbol in chars:
        found = _locate(compact, symbol, cursor)
        if found is None:
            logger.debug("Symbol character %r not located in its element text", symbol.char)
            continue
        out[positions[found]] = remap_symbol(symbol.char)
        cursor = found + 1
    return "".join(out)


def _locate(compact: str, symbol: SymbolChar, start: int) -> int | None:
    """Index in `compact` of the Symbol character: the first place at or after `start` where
    its neighbours match, trying 4, 2, then 1 characters of context on each side."""
    before, after = squash(symbol.before), squash(symbol.after)
    for k in _CONTEXT_STEPS:
        lead = before[-k:]
        index = compact.find(lead + symbol.char + after[:k], start)
        if index != -1:
            return index + len(lead)
    return None


class _Page:
    """Lookups for one page: its size and the text lines / Symbol characters on it."""

    def __init__(self, width: float, height: float) -> None:
        self.width, self.height = width, height
        self.lines: list[tuple[BBox, PageCell]] = []
        self.symbols: list[tuple[BBox, SymbolChar]] = []

    def normalize(self, cell: PageCell | SymbolChar) -> BBox | None:
        return to_bbox(
            cell.left, cell.top, cell.right, cell.bottom, cell.origin, self.width, self.height
        )

    def box(self, bbox: BoundingBox) -> BBox | None:
        return to_bbox(
            bbox.l, bbox.t, bbox.r, bbox.b, bbox.coord_origin.name, self.width, self.height
        )


def _inside(box: BBox, target: BBox) -> bool:
    cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
    return (
        target.x0 - _INSIDE_TOLERANCE <= cx <= target.x1 + _INSIDE_TOLERANCE
        and target.y0 - _INSIDE_TOLERANCE <= cy <= target.y1 + _INSIDE_TOLERANCE
    )


def _tidy(text: str) -> str:
    return re.sub(r"[ \t\r\f\v]+", " ", text).strip()


class _Translator:
    def __init__(
        self,
        doc: DoclingDocument,
        cells: Sequence[PageCell],
        symbols: Sequence[SymbolChar],
        state: SectionState,
    ) -> None:
        self._doc = doc
        self._state = state
        self._pages: dict[int, _Page] = {}
        self.skipped = 0
        for number, item in doc.pages.items():
            self._pages[number] = _Page(item.size.width, item.size.height)
        for cell in cells:
            if (page := self._pages.get(cell.page)) and (box := page.normalize(cell)):
                page.lines.append((box, cell))
        for char in symbols:
            if (page := self._pages.get(char.page)) and (box := page.normalize(char)):
                page.symbols.append((box, char))

    @property
    def state(self) -> SectionState:
        return self._state

    def run(self) -> list[Element]:
        elements: list[Element] = []
        for item, _ in self._doc.iterate_items(included_content_layers=_LAYERS):
            element: Element | None = None
            if isinstance(item, TableItem):
                element = self._table(item)
            elif isinstance(item, PictureItem):
                element = self._figure(item)
            elif isinstance(item, TextItem):
                element = self._text(item)
            else:
                continue
            if element is None:
                self.skipped += 1
            elif element.text or element.kind in (ElementKind.FIGURE, ElementKind.TABLE):
                elements.append(element)
        return elements

    # ---- helpers

    def _provenance(self, prov: Sequence[ProvenanceItem]) -> tuple[Provenance, ...]:
        out = []
        for p in prov:
            page = self._pages.get(p.page_no)
            box = page.box(p.bbox) if page else None
            if box is not None and p.page_no >= 1:
                out.append(Provenance(p.page_no, box))
        return tuple(out)

    def _source(self, provenance: tuple[Provenance, ...]) -> ContentSource:
        lines = [c for p in provenance for c in self._lines_in(p)]
        if lines and sum(c.from_ocr for c in lines) * 2 >= len(lines):
            return ContentSource.OCR
        return ContentSource.TEXT_LAYER

    def _lines_in(self, p: Provenance) -> list[PageCell]:
        page = self._pages.get(p.page)
        return [cell for box, cell in page.lines if _inside(box, p.bbox)] if page else []

    def _symbols_in(self, page_no: int, target: BBox) -> list[SymbolChar]:
        page = self._pages.get(page_no)
        if page is None:
            return []
        hits = [(box, s) for box, s in page.symbols if _inside(box, target)]
        hits.sort(key=lambda h: (round(h[0].y0, 3), h[0].x0))
        return [s for _, s in hits]

    def _fixed(self, text: str, provenance: tuple[Provenance, ...]) -> str:
        for p in provenance:
            text = fix_symbols(text, self._symbols_in(p.page, p.bbox))
        return text

    # ---- items

    def _text(self, item: TextItem) -> Element | None:
        provenance = self._provenance(item.prov)
        if not provenance:
            return None
        label = item.label
        if isinstance(item, TitleItem):
            kind = ElementKind.HEADING
            self._state = SectionState((item.text.strip(),), has_title=True)
        elif isinstance(item, SectionHeaderItem):
            kind = ElementKind.HEADING
            depth = max(1, item.level) + int(self._state.has_title)
            parents = self._state.path[: depth - 1]
            self._state = SectionState((*parents, item.text.strip()), self._state.has_title)
        else:
            kind = _TEXT_KINDS.get(label, ElementKind.TEXT)
        text = _tidy(self._fixed(item.text, provenance))
        return Element(
            kind=kind,
            text=text,
            provenance=provenance,
            section_path=self._state.path,
            source=self._source(provenance),
        )

    def _figure(self, item: PictureItem) -> Element | None:
        provenance = self._provenance(item.prov)
        if not provenance:
            return None
        lines = sorted(
            (
                (cell.page, box.y0, box.x0, cell)
                for p in provenance
                for box, cell in self._pages[p.page].lines
                if _inside(box, p.bbox)
            ),
            key=lambda t: t[:3],
        )
        text = "\n".join(_tidy(t[3].text) for t in lines if t[3].text.strip())
        ocr = bool(lines) and sum(t[3].from_ocr for t in lines) * 2 >= len(lines)
        return Element(
            kind=ElementKind.FIGURE,
            text=text,
            provenance=provenance,
            section_path=self._state.path,
            label=label_of(item.caption_text(self._doc)),
            source=ContentSource.OCR if ocr else ContentSource.TEXT_LAYER,
        )

    def _table(self, item: TableItem) -> Element | None:
        provenance = self._provenance(item.prov)
        if not provenance:
            return None
        grid = self._grid(item, provenance)
        table = TableData(*grid) if grid is not None else None
        return Element(
            kind=ElementKind.TABLE,
            text=table.to_markdown() if table else "",
            provenance=provenance,
            section_path=self._state.path,
            label=label_of(item.caption_text(self._doc)),
            source=self._source(provenance),
            table=table,
        )

    def _grid(
        self, item: TableItem, provenance: tuple[Provenance, ...]
    ) -> tuple[tuple[tuple[str, ...], ...], tuple[tuple[str, ...], ...]] | None:
        """(header_rows, body_rows) with spanning cells repeated, or None for an empty table.

        `TableData.grid` already repeats a spanning cell in every row and column it covers.
        Leading rows whose cells are all column headers form the header.
        """
        raw = item.data.grid
        if not raw or not raw[0]:
            return None
        page_no = provenance[0].page
        page = self._pages[page_no]
        rows: list[tuple[str, ...]] = []
        flags: list[bool] = []
        for row in raw:
            texts = []
            for cell in row:
                text = " ".join(cell.text.split())
                box = page.box(cell.bbox) if cell.bbox is not None else None
                if box is not None and text:
                    text = fix_symbols(text, self._symbols_in(page_no, box))
                texts.append(text)
            rows.append(tuple(texts))
            flags.append(all(cell.column_header for cell in row))
        header = 0
        while header < len(rows) and flags[header]:
            header += 1
        return tuple(rows[:header]), tuple(rows[header:])


def translate(
    doc: DoclingDocument,
    cells: Sequence[PageCell] = (),
    symbols: Sequence[SymbolChar] = (),
    state: SectionState | None = None,
) -> Translation:
    """Translate one converted batch. Pass the previous batch's `state` to keep the heading
    context across batches; page numbers are those of the PDF."""
    translator = _Translator(doc, cells, symbols, state or SectionState())
    elements = translator.run()
    return Translation(elements, translator.state, translator.skipped)
