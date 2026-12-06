"""Docling adapter pieces that need no Docling: geometry, options, the JSON codec."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from procurement_app.library.adapters.outbound.docling import codec
from procurement_app.library.adapters.outbound.docling.geometry import (
    BOTTOM_LEFT,
    TOP_LEFT,
    to_bbox,
)
from procurement_app.library.adapters.outbound.docling.options import (
    OCR_FULL_PAGE,
    OCR_REGIONS,
    DoclingOptions,
    UnsupportedOcrEngineError,
    docling_options,
)
from procurement_app.library.domain.element_json import (
    InvalidElementDataError,
    element_from_json,
    element_to_json,
    provenance_from_json,
    table_from_json,
)
from procurement_app.library.domain.models import (
    Element,
    ElementKind,
    ParsedDocument,
    TableData,
)
from procurement_app.shared.kernel import BBox, ContentSource, Provenance

# ------------------------------------------------------------------ geometry


def test_bottom_left_boxes_flip_to_a_top_left_origin() -> None:
    # A 600x800 pt page; the box hugs the top edge (t=790 is 10 pt below the top).
    box = to_bbox(60, 790, 300, 700, BOTTOM_LEFT, 600, 800)
    assert box == BBox(0.1, 10 / 800, 0.5, 100 / 800)


def test_top_left_boxes_are_only_scaled() -> None:
    assert to_bbox(0, 0, 300, 400, TOP_LEFT, 600, 800) == BBox(0.0, 0.0, 0.5, 0.5)


def test_swapped_and_slightly_outside_boxes_are_fixed_and_clamped() -> None:
    assert to_bbox(300, 400, 0, 0, TOP_LEFT, 600, 800) == BBox(0.0, 0.0, 0.5, 0.5)
    assert to_bbox(-5, -5, 610, 810, TOP_LEFT, 600, 800) == BBox(0.0, 0.0, 1.0, 1.0)


@pytest.mark.parametrize(
    "args",
    [
        (10, 10, 10, 50, TOP_LEFT, 600, 800),  # zero width
        (10, 10, 50, 10, TOP_LEFT, 600, 800),  # zero height
        (700, 10, 800, 50, TOP_LEFT, 600, 800),  # entirely outside
        (math.nan, 0, 1, 1, TOP_LEFT, 600, 800),
        (0, 0, math.inf, 1, TOP_LEFT, 600, 800),
        (0, 0, 1, 1, TOP_LEFT, 0, 800),
    ],
)
def test_boxes_without_area_are_dropped(args: tuple[float, ...]) -> None:
    assert to_bbox(*args) is None  # type: ignore[arg-type]


def test_an_unknown_origin_is_an_error() -> None:
    with pytest.raises(ValueError, match="origin"):
        to_bbox(0, 0, 1, 1, "CENTER", 600, 800)


# ------------------------------------------------------------------ options


def test_ocr_modes_map_to_docling_regions() -> None:
    auto = docling_options("auto", "rapidocr")
    assert (auto.do_ocr, auto.ocr_mode, auto.ocr_engine) == (True, OCR_REGIONS, "rapidocr")
    force = docling_options("force", "tesseract", formula_enrichment=True)
    assert (force.do_ocr, force.ocr_mode, force.ocr_engine) == (True, OCR_FULL_PAGE, "tesseract")
    assert force.formula_enrichment and force.table_structure


@pytest.mark.parametrize(("mode", "engine"), [("off", "rapidocr"), ("auto", "off")])
def test_ocr_is_off_when_the_mode_or_the_engine_is_off(mode: str, engine: str) -> None:
    assert docling_options(mode, engine).do_ocr is False


@pytest.mark.parametrize("engine", ["vision_llm", "azure_document_intelligence"])
def test_engines_without_support_fail_with_a_clear_error(engine: str) -> None:
    with pytest.raises(UnsupportedOcrEngineError, match="not available yet"):
        docling_options("auto", engine)


def test_unknown_values_are_rejected() -> None:
    with pytest.raises(ValueError, match="engine"):
        docling_options("auto", "nope")
    with pytest.raises(ValueError, match="mode"):
        docling_options("sometimes", "rapidocr")


def test_options_round_trip_through_json_and_are_validated_in_the_child() -> None:
    options = docling_options("force", "tesseract")
    assert DoclingOptions.from_json(options.to_json()) == options

    def raw(**changes: object) -> str:
        return json.dumps({**json.loads(options.to_json()), **changes})

    with pytest.raises(UnsupportedOcrEngineError):
        DoclingOptions.from_json(raw(ocr_engine="vision_llm"))
    with pytest.raises(ValueError, match="OCR mode"):
        DoclingOptions.from_json(raw(ocr_mode="partial"))
    with pytest.raises(ValueError, match="batch_pages"):
        DoclingOptions.from_json(raw(batch_pages=0))
    with pytest.raises(ValueError, match="object"):
        DoclingOptions.from_json("[]")
    with pytest.raises(TypeError):
        DoclingOptions.from_json('{"surprise": 1}')


# ------------------------------------------------------------------ element JSON


def sample() -> Element:
    return Element(
        ElementKind.TABLE,
        "| A |\n| --- |\n| 1 |",
        (Provenance(2, BBox(0.1, 0.2, 0.9, 0.8)), Provenance(3, BBox(0.1, 0.0, 0.9, 0.3))),
        section_path=("Electrical", "Limits"),
        label="Table 2",
        source=ContentSource.OCR,
        table=TableData((("A",),), (("1",),), ((("n"),),)),
    )


def test_elements_survive_json_unchanged() -> None:
    element = sample()
    assert element_from_json(json.loads(json.dumps(element_to_json(element)))) == element


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(kind="banner"),
        lambda d: d.update(source="telepathy"),
        lambda d: d.update(text=5),
        lambda d: d.update(label=5),
        lambda d: d.update(section_path="x"),
        lambda d: d.update(section_path=[1]),
        lambda d: d.update(provenance="x"),
        lambda d: d.update(provenance=["x"]),
        lambda d: d.update(provenance=[{"page": "1", "bbox": [0, 0, 1, 1]}]),
        lambda d: d.update(provenance=[{"page": True, "bbox": [0, 0, 1, 1]}]),
        lambda d: d.update(provenance=[{"page": 1, "bbox": [0, 0, 1]}]),
        lambda d: d.update(provenance=[{"page": 1, "bbox": [0, 0, 1, "1"]}]),
        lambda d: d.update(provenance=[{"page": 1, "bbox": [0.5, 0, 0.2, 1]}]),  # x0 > x1
        lambda d: d.update(provenance=[{"page": 1, "bbox": [0, 0, 2, 1]}]),  # outside [0, 1]
        lambda d: d.update(table="x"),
        lambda d: d.update(table={"header_rows": "x", "rows": []}),
        lambda d: d.update(table={"header_rows": [], "rows": [[1]]}),
        lambda d: d.update(table={"header_rows": [], "rows": [["a"]], "row_notes": [[], []]}),
    ],
)
def test_malformed_elements_are_rejected_with_one_error_type(mutate) -> None:  # type: ignore[no-untyped-def]
    data = element_to_json(sample())
    mutate(data)
    with pytest.raises(InvalidElementDataError):
        element_from_json(data)


def test_non_objects_are_rejected() -> None:
    with pytest.raises(InvalidElementDataError):
        element_from_json([])
    assert table_from_json(None) is None
    with pytest.raises(InvalidElementDataError):
        provenance_from_json(None)


# ------------------------------------------------------------------ result files


def parsed() -> ParsedDocument:
    return ParsedDocument(3, (sample(),), pages_without_text_layer=(3,))


def test_a_result_file_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "result.json"
    codec.write_text_atomic(path, codec.encode_result(parsed()))
    assert codec.decode_result(path) == parsed()
    assert not (tmp_path / "result.json.tmp").exists()


def write(tmp_path: Path, content: str | dict[str, object]) -> Path:
    path = tmp_path / "result.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    return path


GOOD = {"page_count": 1, "elements": []}


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        '{"page_count": NaN, "elements": []}',
        {"elements": []},
        {"page_count": 0, "elements": []},
        {"page_count": True, "elements": []},
        {"page_count": "3", "elements": []},
        {"page_count": 1},
        {"page_count": 1, "elements": [], "pages_without_text_layer": "x"},
        {"page_count": 1, "elements": [], "pages_without_text_layer": [True]},
        {"page_count": 1, "elements": [{"kind": "text"}]},
    ],
)
def test_invalid_result_files_are_rejected(
    tmp_path: Path, content: str | dict[str, object]
) -> None:
    with pytest.raises(codec.InvalidParseResultError):
        codec.decode_result(write(tmp_path, content))


def test_missing_and_oversized_result_files_are_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(codec.InvalidParseResultError, match="no result"):
        codec.decode_result(tmp_path / "missing.json")
    monkeypatch.setattr(codec, "MAX_RESULT_BYTES", 10)
    with pytest.raises(codec.InvalidParseResultError, match="too large"):
        codec.decode_result(write(tmp_path, GOOD))


def text_element(text: str = "x", overrides: dict[str, object] | None = None) -> dict[str, object]:
    data = element_to_json(Element(ElementKind.TEXT, text, (Provenance(1, BBox(0, 0, 1, 1)),)))
    data.update(overrides or {})
    return data


def test_the_default_caps_fit_real_datasheets() -> None:
    assert codec.MAX_ELEMENTS >= 200_000 and codec.MAX_ELEMENT_TEXT_CHARS >= 100_000


def test_too_many_elements_are_rejected_without_decoding_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(codec, "MAX_ELEMENTS", 2)
    at_limit = write(tmp_path, {"page_count": 1, "elements": [text_element()] * 2})
    assert len(codec.decode_result(at_limit).elements) == 2

    over = write(tmp_path, {"page_count": 1, "elements": [text_element(), text_element(), "x"]})
    with pytest.raises(codec.InvalidParseResultError, match="3 elements; the limit is 2"):
        codec.decode_result(over)


@pytest.mark.parametrize(
    "overrides",
    [
        {"text": "SECRET" * 3},
        {"label": "SECRET" * 3},
        {"section_path": ["ok", "SECRET" * 3]},
        {"table": {"header_rows": [["SECRET" * 3]], "rows": []}},
        {"table": {"header_rows": [], "rows": [["ok", "SECRET" * 3]]}},
        {"table": {"header_rows": [], "rows": [["ok"]], "row_notes": [["SECRET" * 3]]}},
    ],
)
def test_an_oversized_string_is_rejected_and_not_echoed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, overrides: dict[str, object]
) -> None:
    monkeypatch.setattr(codec, "MAX_ELEMENT_TEXT_CHARS", 17)
    ok = text_element("o" * 17, {"label": "l" * 17})
    path = write(tmp_path, {"page_count": 1, "elements": [ok, text_element(overrides=overrides)]})

    with pytest.raises(codec.InvalidParseResultError) as caught:
        codec.decode_result(path)

    assert str(caught.value) == "element 1 has a text of 18 characters; the limit is 17"
    assert "SECRET" not in str(caught.value)


def test_nan_cannot_be_written(tmp_path: Path) -> None:
    bad = Element(ElementKind.TEXT, "x", (Provenance(1, BBox(0, 0, 1, 1)),))
    object.__setattr__(bad.provenance[0].bbox, "x0", math.nan)
    with pytest.raises(ValueError, match="JSON"):
        codec.encode_result(ParsedDocument(1, (bad,)))


# ------------------------------------------------------------------ progress files


def test_progress_files_are_read_defensively(tmp_path: Path) -> None:
    path = tmp_path / "progress.json"
    assert codec.read_progress(path) is None  # not written yet
    path.write_text(codec.encode_progress(2, 5))
    assert codec.read_progress(path) == (2, 5)
    for bad in (
        "{",
        "[]",
        '{"pages_done": 1}',
        '{"pages_done": 6, "pages_total": 5}',
        '{"pages_done": -1, "pages_total": 5}',
        '{"pages_done": 0, "pages_total": 0}',
        '{"pages_done": true, "pages_total": 5}',
        '{"pages_done": "1", "pages_total": 5}',
        " " * 2000,
    ):
        path.write_text(bad)
        assert codec.read_progress(path) is None, bad
