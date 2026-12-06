"""Structure-aware chunking: cleaned layout elements in, indexable chunks out.

Pure and deterministic (ids come from an injected factory). The rules:

- A heading closes the running prose chunk and is never a chunk itself; page furniture is
  ignored. A change of section or of content source also closes the prose chunk, so no
  chunk crosses a section.
- Prose (text, list items, formulas, footnotes, captions without a table or figure) is cut
  at sentence boundaries into chunks of at most `max_chars`, and the next chunk of the same
  section starts with the trailing whole sentences that fit in `overlap_chars`.
- A table never overlaps data rows. Every chunk of it repeats the caption, the header rows
  and the group banner it sits under (e.g. "Holdover"), so a row slice stays readable.
- A figure becomes its caption + parser text, plus one `VISION_MODEL` chunk when a figure
  description is supplied for it.
- `embed_text` is `"<title> | <section path> | <label>\\n<text>"`; `text` is the part that is
  shown and cited. The whole `embed_text` stays within `max_chars`, except for a single table
  row that is longer than that on its own (kept whole, logged at WARNING).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

from procurement_app.library.domain.models import (
    Chunk,
    Element,
    ElementKind,
    FigureDescription,
    TableData,
)
from procurement_app.shared.kernel import ContentSource, Provenance

logger = logging.getLogger(__name__)

MIN_MAX_CHARS = 20

# A boundary is sentence punctuation followed by whitespace, or a line break.
_BOUNDARY = re.compile(r"(?<=[.!?])\s+|\n+")
# A period after one of these ends an abbreviation, not a sentence ("Rev. 6", "Fig. 3").
_ABBREVIATIONS = frozenset({"rev", "fig", "no", "min", "typ", "max", "approx", "vs", "eq", "tab"})
_LABEL = re.compile(r"^\s*(table|fig(?:ure)?)\.?\s*(\d+[A-Za-z]?)", re.IGNORECASE)
_PROSE_KINDS = frozenset(
    {
        ElementKind.TEXT,
        ElementKind.LIST_ITEM,
        ElementKind.FORMULA,
        ElementKind.FOOTNOTE,
        ElementKind.CAPTION,
    }
)


@dataclass(frozen=True, slots=True)
class _Unit:
    """A sentence (or a fitted piece of one) of a prose element."""

    text: str
    kind: ElementKind
    provenance: tuple[Provenance, ...]
    element: int  # index of the element it came from


def chunk_elements(
    document_id: UUID,
    title: str,
    elements: Sequence[Element],
    *,
    max_chars: int = 1200,
    overlap_chars: int = 200,
    figure_descriptions: Mapping[int, FigureDescription] | None = None,
    new_id: Callable[[], UUID] = uuid4,
) -> list[Chunk]:
    """Chunks in reading order with contiguous ordinals `0..N-1`.

    `figure_descriptions` maps an index into `elements` to what the vision model read from
    that figure.
    """
    if max_chars < MIN_MAX_CHARS:
        raise ValueError(f"max_chars must be >= {MIN_MAX_CHARS}")
    if overlap_chars < 0:
        raise ValueError("overlap_chars must be >= 0")
    chunker = _Chunker(document_id, title, max_chars, overlap_chars, new_id)
    descriptions = figure_descriptions or {}
    captions, consumed = _pair_captions(elements)
    for index, element in enumerate(elements):
        if index in consumed or element.kind is ElementKind.PAGE_FURNITURE:
            continue
        if element.kind is ElementKind.HEADING:
            chunker.flush_prose()
        elif element.kind is ElementKind.TABLE:
            chunker.flush_prose()
            chunker.add_table(element, _caption(elements, captions.get(index)))
        elif element.kind is ElementKind.FIGURE:
            chunker.flush_prose()
            chunker.add_figure(
                element, _caption(elements, captions.get(index)), descriptions.get(index)
            )
        else:
            chunker.add_prose(index, element)
    chunker.flush_prose()
    return chunker.chunks


# ---------------------------------------------------------------- the chunker


class _Chunker:
    def __init__(
        self,
        document_id: UUID,
        title: str,
        max_chars: int,
        overlap_chars: int,
        new_id: Callable[[], UUID],
    ) -> None:
        self._document_id = document_id
        self._title = title.strip()
        self._max = max_chars
        self._overlap = overlap_chars
        self._new_id = new_id
        self.chunks: list[Chunk] = []
        self._buffer: list[_Unit] = []
        self._key: tuple[tuple[str, ...], ContentSource] | None = None

    # -- shared helpers

    def _header(
        self, section_path: tuple[str, ...], label: str | None = None, group: str | None = None
    ) -> str:
        parts = [self._title, " > ".join(section_path), label or "", group or ""]
        header = " | ".join(p.strip() for p in parts if p.strip())
        cap = self._max // 4  # a very long section path must not starve the text
        return header if len(header) <= cap else header[: cap - 1] + "…"

    def _budget(self, header: str) -> int:
        """Characters left for the text once the header and its newline are in `embed_text`."""
        return max(1, self._max - (len(header) + 1 if header else 0))

    def _emit(
        self,
        kind: ElementKind,
        text: str,
        header: str,
        provenance: tuple[Provenance, ...],
        section_path: tuple[str, ...],
        source: ContentSource,
    ) -> None:
        embed_text = f"{header}\n{text}" if header else text
        self.chunks.append(
            Chunk(
                id=self._new_id(),
                document_id=self._document_id,
                ordinal=len(self.chunks),
                kind=kind,
                text=text,
                embed_text=embed_text,
                provenance=provenance,
                section_path=section_path,
                source=source,
            )
        )

    # -- prose

    def add_prose(self, index: int, element: Element) -> None:
        key = (element.section_path, element.source)
        if key != self._key:
            self.flush_prose()
            self._key = key
        budget = self._budget(self._header(element.section_path))
        for sentence in split_sentences(element.text):
            for piece in _fit(sentence, budget):
                self._buffer.append(_Unit(piece, element.kind, element.provenance, index))

    def flush_prose(self) -> None:
        units, key = self._buffer, self._key
        self._buffer, self._key = [], None
        if not units or key is None:
            return
        section_path, source = key
        header = self._header(section_path)
        for start, end in _windows(units, self._budget(header), self._overlap):
            window = units[start:end]
            kinds = {u.kind for u in window}
            self._emit(
                kinds.pop() if len(kinds) == 1 else ElementKind.TEXT,
                _join(window),
                header,
                _union(u.provenance for u in window),
                section_path,
                source,
            )

    # -- tables

    def add_table(self, element: Element, caption: Element | None) -> None:
        label = element.label or _label_of(caption)
        prefix = f"{caption.text.strip()}\n" if caption is not None and caption.text.strip() else ""
        provenance = _union(([caption.provenance] if caption else []) + [element.provenance])
        table = element.table
        segments = _segments(table) if table is not None else []
        if table is None or not segments:
            self._add_table_text(element, prefix, label, provenance)
            return
        width = max(len(r) for r in (*table.header_rows, *table.rows))
        for group, rows in segments:
            header = self._header(element.section_path, label, group)
            self._add_row_slices(element, table, prefix, header, group, rows, width, provenance)

    def _add_row_slices(
        self,
        element: Element,
        table: TableData,
        prefix: str,
        header: str,
        group: str | None,
        rows: list[int],
        width: int,
        provenance: tuple[Provenance, ...],
    ) -> None:
        def render(chosen: list[int]) -> str:
            return prefix + _slice(table, group, chosen, width).strip()

        def fits(chosen: list[int]) -> bool:
            return len(header) + 1 + len(render(chosen)) <= self._max

        position = 0
        while position < len(rows):
            end = position + 1
            while end < len(rows) and fits(rows[position : end + 1]):
                end += 1
            chosen = rows[position:end]
            if not fits(chosen):
                logger.warning(
                    "table row %d does not fit in %d characters; kept whole", chosen[0], self._max
                )
            self._emit(
                ElementKind.TABLE,
                render(chosen),
                header,
                provenance,
                element.section_path,
                element.source,
            )
            position = end

    def _add_table_text(
        self,
        element: Element,
        prefix: str,
        label: str | None,
        provenance: tuple[Provenance, ...],
    ) -> None:
        """A table without a readable grid: split its markdown/text by lines."""
        header = self._header(element.section_path, label)
        lines = [ln for ln in (prefix + element.text).split("\n") if ln.strip()]
        budget = self._budget(header)
        current: list[str] = []
        for line in lines:
            if current and len("\n".join([*current, line])) > budget:
                self._emit_table_text(element, current, header, provenance)
                current = []
            current.append(line)
        if current:
            self._emit_table_text(element, current, header, provenance)

    def _emit_table_text(
        self,
        element: Element,
        lines: list[str],
        header: str,
        provenance: tuple[Provenance, ...],
    ) -> None:
        text = "\n".join(lines)
        if len(header) + 1 + len(text) > self._max:
            logger.warning("a table line does not fit in %d characters; kept whole", self._max)
        self._emit(
            ElementKind.TABLE, text, header, provenance, element.section_path, element.source
        )

    # -- figures

    def add_figure(
        self,
        element: Element,
        caption: Element | None,
        description: FigureDescription | None,
    ) -> None:
        label = element.label or _label_of(caption)
        header = self._header(element.section_path, label)
        provenance = _union(([caption.provenance] if caption else []) + [element.provenance])
        parts = [caption.text.strip() if caption else "", element.text.strip()]
        text = "\n".join(p for p in parts if p)
        if text:
            self._emit_figure(element, text, header, provenance, element.source)
        if description is not None:
            vision = description.to_text(label).strip()
            if vision:
                self._emit_figure(element, vision, header, provenance, ContentSource.VISION_MODEL)

    def _emit_figure(
        self,
        element: Element,
        text: str,
        header: str,
        provenance: tuple[Provenance, ...],
        source: ContentSource,
    ) -> None:
        budget = self._budget(header)
        units = [
            _Unit(piece, ElementKind.FIGURE, provenance, 0)
            for sentence in split_sentences(text)
            for piece in _fit(sentence, budget)
        ]
        for start, end in _windows(units, budget, 0):
            self._emit(
                ElementKind.FIGURE,
                _join(units[start:end]),
                header,
                provenance,
                element.section_path,
                source,
            )


# ---------------------------------------------------------------- prose helpers


def split_sentences(text: str) -> list[str]:
    """Sentences of `text`: cut after . ! ? plus whitespace and at line breaks, but not
    after abbreviations such as "Rev." or "Fig."; decimals ("1.5 V") never split."""
    pieces: list[str] = []
    start = 0
    for match in _BOUNDARY.finditer(text):
        piece = text[start : match.start()]
        if piece.endswith(".") and _is_abbreviation(piece):
            continue
        pieces.append(piece)
        start = match.end()
    pieces.append(text[start:])
    return [p.strip() for p in pieces if p.strip()]


def _is_abbreviation(piece: str) -> bool:
    words = piece.rstrip(".").split()
    return bool(words) and words[-1].lower() in _ABBREVIATIONS


def _fit(text: str, budget: int) -> list[str]:
    """`text` as pieces of at most `budget` characters: whole, else cut at spaces, else hard."""
    if len(text) <= budget:
        return [text]
    pieces: list[str] = []
    current = ""
    for word in text.split():
        while len(word) > budget:  # a single token longer than the budget: hard cut
            if current:
                pieces.append(current)
                current = ""
            pieces.append(word[:budget])
            word = word[budget:]
        if current and len(current) + 1 + len(word) > budget:
            pieces.append(current)
            current = word
        else:
            current = f"{current} {word}" if current else word
    if current:
        pieces.append(current)
    return pieces


def _joined_len(units: Sequence[_Unit]) -> int:
    return sum(len(u.text) for u in units) + max(0, len(units) - 1)  # one separator char each


def _join(units: Sequence[_Unit]) -> str:
    """Sentences of one element are joined by a space, elements by a line break."""
    out = ""
    for position, unit in enumerate(units):
        if position:
            out += " " if unit.element == units[position - 1].element else "\n"
        out += unit.text
    return out


def _windows(units: Sequence[_Unit], budget: int, overlap: int) -> list[tuple[int, int]]:
    """`(start, end)` slices of `units`, each joining to at most `budget` characters.

    A slice starts with the trailing units of the previous one that fit in `overlap`
    characters (dropped when they would leave no room for the next unit) and always adds at
    least one new unit, so the walk advances.
    """
    windows: list[tuple[int, int]] = []
    count, first_new, start = len(units), 0, 0
    while first_new < count:
        begin = start
        while begin < first_new and _joined_len(units[begin : first_new + 1]) > budget:
            begin += 1
        end = first_new + 1
        while end < count and _joined_len(units[begin : end + 1]) <= budget:
            end += 1
        windows.append((begin, end))
        first_new = end
        start = end
        while start - 1 > begin and _joined_len(units[start - 1 : end]) <= overlap:
            start -= 1
    return windows


def _union(groups: Iterable[tuple[Provenance, ...]]) -> tuple[Provenance, ...]:
    """Every provenance once, in first-seen order."""
    seen: dict[Provenance, None] = {}
    for group in groups:
        for provenance in group:
            seen.setdefault(provenance)
    return tuple(seen)


# ---------------------------------------------------------------- captions


def _label_of(caption: Element | None) -> str | None:
    if caption is None:
        return None
    if caption.label:
        return caption.label
    return _label_in(caption.text)


def _label_in(text: str) -> str | None:
    match = _LABEL.match(text)
    if not match:
        return None
    word = "Table" if match.group(1).lower() == "table" else "Figure"
    return f"{word} {match.group(2)}"


def _caption(elements: Sequence[Element], index: int | None) -> Element | None:
    return elements[index] if index is not None else None


def _pair_captions(elements: Sequence[Element]) -> tuple[dict[int, int], set[int]]:
    """Pair each caption with the adjacent table or figure of its section.

    Returns `{target index: caption index}` and the set of caption indexes that were paired
    (those are not chunked as prose). A matching label wins; otherwise a caption goes above
    a table and below a figure, the usual datasheet layout.
    """
    targets = {ElementKind.TABLE, ElementKind.FIGURE}
    paired: dict[int, int] = {}
    for index, caption in enumerate(elements):
        if caption.kind is not ElementKind.CAPTION:
            continue
        candidates = [
            (position, elements[position])
            for position in (index + 1, index - 1)
            if 0 <= position < len(elements)
            and elements[position].kind in targets
            and elements[position].section_path == caption.section_path
            and position not in paired
        ]
        # Order: the next table, the previous figure, then whatever else is adjacent.
        candidates.sort(
            key=lambda c: (
                0
                if (c[0] > index and c[1].kind is ElementKind.TABLE)
                or (c[0] < index and c[1].kind is ElementKind.FIGURE)
                else 1
            )
        )
        wanted = _label_of(caption)
        chosen = next(
            (p for p, e in candidates if wanted is not None and e.label == wanted),
            next(
                (p for p, e in candidates if wanted is None or e.label in (None, wanted)),
                None,
            ),
        )
        if chosen is not None:
            paired[chosen] = index
    return paired, set(paired.values())


# ---------------------------------------------------------------- tables


def _banner(row: tuple[str, ...], notes: tuple[str, ...]) -> str | None:
    """The group name when `row` is a section banner inside a table body, else None.

    A banner is a spanning cell (every column holds the same text after expansion) or a
    row with text only in the first column and no footnotes.
    """
    cells = tuple(c.strip() for c in row)
    if len(cells) < 2 or not cells[0]:
        return None
    if len(set(cells)) == 1:
        return cells[0]
    if not any(cells[1:]) and not notes:
        return cells[0]
    return None


def _segments(table: TableData) -> list[tuple[str | None, list[int]]]:
    """Data rows grouped under the banner they follow: `(group name or None, row indexes)`.
    Banner rows themselves are not data and never appear in the indexes."""
    segments: list[tuple[str | None, list[int]]] = []
    group: str | None = None
    current: list[int] = []
    for index, row in enumerate(table.rows):
        name = _banner(row, table.notes_for(index))
        if name is None:
            current.append(index)
            continue
        if current:
            segments.append((group, current))
        group, current = name, []
    if current:
        segments.append((group, current))
    return segments


def _slice(table: TableData, group: str | None, rows: list[int], width: int) -> str:
    """Markdown of the given data rows under the table header, led by the group row."""
    body = [table.rows[i] for i in rows]
    notes = [table.notes_for(i) for i in rows]
    if group is not None:
        body.insert(0, (group,) + ("",) * (width - 1))
        notes.insert(0, ())
    return TableData(
        table.header_rows, tuple(body), tuple(notes) if any(notes) else ()
    ).to_markdown()
