"""AskAboutRegion with fakes, and end to end with real pdfium + the real vision adapter
against a fake OpenAI server (AC1: "which pin is CLK?" on a synthetic pinout page)."""

from __future__ import annotations

import base64
from pathlib import Path
from uuid import UUID, uuid4

import openai
import pytest

from procurement_app.diagram.adapters.outbound.openai_compat.vision import OpenAICompatVision
from procurement_app.diagram.application.ask_region import AskAboutRegion
from procurement_app.diagram.application.ports import VisionModelError
from procurement_app.diagram.domain.models import RegionQuestion
from procurement_app.library.adapters.outbound.pdfium.renderer import PdfiumRenderer
from procurement_app.shared import kpis
from procurement_app.shared.kernel import (
    BBox,
    DocumentNotFoundError,
    DocumentNotReadyError,
    PageOutOfRangeError,
)
from tests.fake_vision_server import FakeVisionServer, serve
from tests.fakes import FakeFileLocator, FakePageRenderer, FakeVisionModel, RecordingTelemetry
from tests.pdfs import make_pinout_pdf

BOX = BBox(0.1, 0.1, 0.5, 0.5)
PINOUT = BBox(0.1, 0.08, 0.35, 0.25)


def _use_case(
    tmp_path: Path,
    *,
    renderer: FakePageRenderer | None = None,
    vision: FakeVisionModel | None = None,
    files: FakeFileLocator | None = None,
    telemetry: RecordingTelemetry | None = None,
    dpi: int = 220,
) -> AskAboutRegion:
    return AskAboutRegion(
        files=files or FakeFileLocator(tmp_path),
        renderer=renderer or FakePageRenderer(),
        vision=vision or FakeVisionModel(),
        dpi=dpi,
        telemetry=telemetry or RecordingTelemetry(),
    )


def test_the_crop_words_and_question_reach_the_vision_model(tmp_path: Path) -> None:
    doc = uuid4()
    renderer = FakePageRenderer(png=b"\x89PNG-crop", words="VDD 10 CLK 6 GND 5")
    vision = FakeVisionModel(reply="Pin 6 is CLK.")
    use_case = _use_case(tmp_path, renderer=renderer, vision=vision, dpi=300)

    result = use_case.execute(RegionQuestion(doc, 2, BOX, "  which pin is CLK?  "))

    assert result.text == "Pin 6 is CLK."
    assert result.crop_png == b"\x89PNG-crop"  # exactly what the model saw
    assert result.region_text == "VDD 10 CLK 6 GND 5"
    assert renderer.renders == [(2, BOX, 300)]
    image, question, context = vision.calls[0]
    assert image == b"\x89PNG-crop" and question == "which pin is CLK?"
    assert "CLK 6" in context and "Page 2" in context


def test_a_region_without_text_layer_words_says_so(tmp_path: Path) -> None:
    vision = FakeVisionModel()
    _use_case(tmp_path, vision=vision).execute(RegionQuestion(uuid4(), 1, BOX, "q"))
    assert "no words" in vision.calls[0][2]


def test_answer_returns_the_text_for_the_agent_tool(tmp_path: Path) -> None:
    use_case = _use_case(tmp_path, vision=FakeVisionModel(reply="About 0.55 V."))
    assert use_case.answer(uuid4(), 3, BOX, "VF at 1 A?") == "About 0.55 V."
    with pytest.raises(ValueError, match="too small"):
        use_case.answer(uuid4(), 3, BBox(0.1, 0.1, 0.11, 0.11), "q")


def test_records_a_success_kpi(tmp_path: Path) -> None:
    t = RecordingTelemetry()
    _use_case(tmp_path, telemetry=t).execute(RegionQuestion(uuid4(), 1, BOX, "q"))
    assert t.labels_of(kpis.REGION_QUESTIONS) == [{"outcome": "success"}]


@pytest.mark.parametrize(
    ("kind", "error"),
    [
        ("missing", DocumentNotFoundError),
        ("not_ready", DocumentNotReadyError),
        ("page", PageOutOfRangeError),
        ("vision", VisionModelError),
    ],
)
def test_failures_are_counted_and_propagate(
    tmp_path: Path, kind: str, error: type[Exception]
) -> None:
    doc = uuid4()
    files = FakeFileLocator(
        tmp_path,
        missing={doc} if kind == "missing" else set(),
        not_ready={doc} if kind == "not_ready" else set(),
    )
    renderer = FakePageRenderer(page_count=1 if kind == "page" else None)
    vision = FakeVisionModel(error=VisionModelError("down") if kind == "vision" else None)
    t = RecordingTelemetry()
    use_case = _use_case(tmp_path, renderer=renderer, vision=vision, files=files, telemetry=t)
    with pytest.raises(error):
        use_case.execute(RegionQuestion(doc, 2, BOX, "q"))
    assert t.labels_of(kpis.REGION_QUESTIONS) == [
        {"outcome": "failure", "error_type": error.__name__}
    ]


def test_a_stored_pdf_that_vanished_is_a_document_not_found(tmp_path: Path) -> None:
    doc = uuid4()
    use_case = AskAboutRegion(
        files=FakeFileLocator(tmp_path),
        renderer=PdfiumRenderer(),
        vision=FakeVisionModel(),
    )
    with pytest.raises(DocumentNotFoundError):
        use_case.execute(RegionQuestion(doc, 1, BOX, "q"))  # no file written


# ---------------------------------------------------------------- AC1: end to end on a PDF


def _pinout_document(tmp_path: Path) -> UUID:
    doc = uuid4()
    (tmp_path / f"{doc}.pdf").write_bytes(make_pinout_pdf())
    return doc


def test_pin_question_extracts_clk_and_sends_words_and_crop_to_the_fake_openai_server(
    tmp_path: Path,
) -> None:
    doc = _pinout_document(tmp_path)
    fake = FakeVisionServer(reply="CLK is pin 6.")
    telemetry = RecordingTelemetry()
    with serve(fake) as url:
        client = openai.OpenAI(base_url=url, api_key="sk-test", timeout=10.0, max_retries=0)
        use_case = AskAboutRegion(
            files=FakeFileLocator(tmp_path),
            renderer=PdfiumRenderer(),
            vision=OpenAICompatVision(
                client, model="vision-test", provider="openai", telemetry=telemetry
            ),
            telemetry=telemetry,
        )
        result = use_case.execute(RegionQuestion(doc, 1, PINOUT, "which pin is CLK?"))

    assert result.text == "CLK is pin 6."
    assert result.region_text == "VDD 10 CLK 6 GND 5"
    user = fake.requests[0]["messages"][1]["content"]
    assert "CLK 6" in user[0]["text"] and "which pin is CLK?" in user[0]["text"]
    sent = user[1]["image_url"]["url"]
    assert sent.startswith("data:image/png;base64,")
    assert base64.b64decode(sent.split(",", 1)[1]) == result.crop_png  # the exact thumbnail
    assert result.crop_png.startswith(b"\x89PNG")
    names = [name for name, _, _ in telemetry.records]
    assert kpis.REGION_QUESTIONS.name in names and kpis.MODEL_CALLS.name in names
    assert kpis.MODEL_TOKENS.name in names
