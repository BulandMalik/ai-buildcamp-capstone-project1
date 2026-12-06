"""The child process hands its result to the worker as JSON files: never pickle.

The worker treats the child's output as untrusted input: it is size-capped, parsed with a
strict decoder, and rebuilt through the domain constructors (`element_json`), which
re-validate every page and bounding box.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from procurement_app.library.domain.element_json import element_from_json, element_to_json
from procurement_app.library.domain.models import Element, ParsedDocument

MAX_RESULT_BYTES = 256 * 1024 * 1024
MAX_PROGRESS_BYTES = 1024
# Far above any real datasheet; they bound the work the worker does after the child's time limit.
MAX_ELEMENTS = 200_000
MAX_ELEMENT_TEXT_CHARS = 100_000  # per string: text, label, section heading, table cell


class InvalidParseResultError(ValueError):
    """The child's output file is missing, too large or not a valid parse result."""


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not valid JSON")


def encode_result(parsed: ParsedDocument) -> str:
    return json.dumps(
        {
            "page_count": parsed.page_count,
            "pages_without_text_layer": list(parsed.pages_without_text_layer),
            "elements": [element_to_json(e) for e in parsed.elements],
        },
        ensure_ascii=False,
        allow_nan=False,
    )


def write_text_atomic(path: Path, text: str) -> None:
    """Write then rename, so a reader never sees half a file."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def decode_result(path: Path) -> ParsedDocument:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise InvalidParseResultError("the parser wrote no result") from exc
    if size > MAX_RESULT_BYTES:
        raise InvalidParseResultError(f"the parser result is too large ({size} bytes)")
    try:
        data = json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)
        if not isinstance(data, dict):
            raise InvalidParseResultError("the parser result must be a JSON object")
        page_count = data.get("page_count")
        without_text = data.get("pages_without_text_layer", [])
        elements = data.get("elements")
        if not isinstance(page_count, int) or isinstance(page_count, bool) or page_count < 1:
            raise InvalidParseResultError("page_count must be a positive integer")
        if not isinstance(without_text, list) or not all(
            isinstance(p, int) and not isinstance(p, bool) for p in without_text
        ):
            raise InvalidParseResultError("pages_without_text_layer must be a list of integers")
        if not isinstance(elements, list):
            raise InvalidParseResultError("elements must be a list")
        if len(elements) > MAX_ELEMENTS:
            raise InvalidParseResultError(
                f"the parser result has {len(elements)} elements; the limit is {MAX_ELEMENTS}"
            )
        decoded = tuple(element_from_json(e) for e in elements)
        for index, element in enumerate(decoded):
            _check_text_sizes(index, element)
        return ParsedDocument(
            page_count=page_count,
            elements=decoded,
            pages_without_text_layer=tuple(without_text),
        )
    except (ValueError, OSError) as exc:  # JSON and element errors are ValueErrors too
        if isinstance(exc, InvalidParseResultError):
            raise
        raise InvalidParseResultError(f"invalid parser result: {exc}") from exc


def _check_text_sizes(index: int, element: Element) -> None:
    """Reject an oversized string; the message gives sizes only, never the text."""
    strings = [element.text, element.label or "", *element.section_path]
    if element.table is not None:
        for grid in (element.table.header_rows, element.table.rows, element.table.row_notes):
            strings += [cell for row in grid for cell in row]
    longest = max(len(s) for s in strings)
    if longest > MAX_ELEMENT_TEXT_CHARS:
        raise InvalidParseResultError(
            f"element {index} has a text of {longest} characters; "
            f"the limit is {MAX_ELEMENT_TEXT_CHARS}"
        )


def read_progress(path: Path) -> tuple[int, int] | None:
    """(pages_done, pages_total) from the child's progress file, or None if not readable yet."""
    try:
        if path.stat().st_size > MAX_PROGRESS_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        done, total = data["pages_done"], data["pages_total"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    ok = all(isinstance(n, int) and not isinstance(n, bool) for n in (done, total))
    return (done, total) if ok and total >= 1 and 0 <= done <= total else None


def encode_progress(pages_done: int, pages_total: int) -> str:
    return json.dumps({"pages_done": pages_done, "pages_total": pages_total})
