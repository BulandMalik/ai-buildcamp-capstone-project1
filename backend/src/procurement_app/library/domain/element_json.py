"""Elements as plain JSON-able dicts, and back, with strict validation.

Two adapters use this: the Docling child process hands its result to the worker as JSON
(never pickle), and the Postgres adapter stores provenance and tables as `jsonb`. Decoding
goes through the domain constructors, so every bounding box and page is re-validated no
matter where the data came from.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeGuard

from procurement_app.library.domain.models import Element, ElementKind, TableData
from procurement_app.shared.kernel import BBox, ContentSource, Provenance


class InvalidElementDataError(ValueError):
    """The data does not describe a valid element."""


def provenance_to_json(provenance: tuple[Provenance, ...]) -> list[dict[str, Any]]:
    return [
        {"page": p.page, "bbox": [p.bbox.x0, p.bbox.y0, p.bbox.x1, p.bbox.y1]} for p in provenance
    ]


def provenance_from_json(data: Any) -> tuple[Provenance, ...]:
    if not isinstance(data, list):
        raise InvalidElementDataError("provenance must be a list")
    out = []
    for item in data:
        if not isinstance(item, Mapping):
            raise InvalidElementDataError("provenance entries must be objects")
        page, box = item.get("page"), item.get("bbox")
        if not _is_int(page) or not _is_number_list(box, 4):
            raise InvalidElementDataError("provenance needs an integer page and four numbers")
        try:
            out.append(Provenance(page, BBox(*(float(c) for c in box))))
        except ValueError as exc:  # InvalidBBoxError is a ValueError
            raise InvalidElementDataError(str(exc)) from exc
    return tuple(out)


def table_to_json(table: TableData | None) -> dict[str, Any] | None:
    if table is None:
        return None
    return {
        "header_rows": [list(r) for r in table.header_rows],
        "rows": [list(r) for r in table.rows],
        "row_notes": [list(n) for n in table.row_notes],
    }


def table_from_json(data: Any) -> TableData | None:
    if data is None:
        return None
    if not isinstance(data, Mapping):
        raise InvalidElementDataError("table must be an object or null")
    try:
        return TableData(
            _grid(data.get("header_rows")),
            _grid(data.get("rows")),
            _grid(data.get("row_notes", [])),
        )
    except ValueError as exc:
        raise InvalidElementDataError(str(exc)) from exc


def element_to_json(element: Element) -> dict[str, Any]:
    return {
        "kind": element.kind.value,
        "text": element.text,
        "label": element.label,
        "source": element.source.value,
        "section_path": list(element.section_path),
        "provenance": provenance_to_json(element.provenance),
        "table": table_to_json(element.table),
    }


def element_from_json(data: Any) -> Element:
    if not isinstance(data, Mapping):
        raise InvalidElementDataError("an element must be an object")
    text, label, path = data.get("text"), data.get("label"), data.get("section_path", [])
    if not isinstance(text, str) or not (label is None or isinstance(label, str)):
        raise InvalidElementDataError("text and label must be strings")
    if not isinstance(path, list) or not all(isinstance(s, str) for s in path):
        raise InvalidElementDataError("section_path must be a list of strings")
    try:
        kind = ElementKind(str(data.get("kind")))
        source = ContentSource(str(data.get("source", ContentSource.TEXT_LAYER.value)))
    except ValueError as exc:
        raise InvalidElementDataError(str(exc)) from exc
    return Element(
        kind=kind,
        text=text,
        provenance=provenance_from_json(data.get("provenance")),
        section_path=tuple(path),
        label=label,
        source=source,
        table=table_from_json(data.get("table")),
    )


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number_list(value: object, length: int) -> TypeGuard[list[float]]:
    return (
        isinstance(value, list)
        and len(value) == length
        and all(isinstance(c, int | float) and not isinstance(c, bool) for c in value)
    )


def _grid(value: Any) -> tuple[tuple[str, ...], ...]:
    if not isinstance(value, list):
        raise InvalidElementDataError("a table grid must be a list of rows")
    rows = []
    for row in value:
        if not isinstance(row, list) or not all(isinstance(c, str) for c in row):
            raise InvalidElementDataError("table rows must be lists of strings")
        rows.append(tuple(row))
    return tuple(rows)
