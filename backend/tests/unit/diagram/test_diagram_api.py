"""`POST /api/documents/{id}/regions/ask`: validation, status codes, key-safe failures."""

from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import openai
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from procurement_app.diagram.adapters.inbound.http import UNAVAILABLE_MESSAGE, diagram_router
from procurement_app.diagram.adapters.outbound.openai_compat.vision import OpenAICompatVision
from procurement_app.diagram.application.ask_region import AskAboutRegion
from procurement_app.diagram.application.ports import VisionModelError
from procurement_app.library.adapters.outbound.pdfium.renderer import PdfiumRenderer
from tests.fake_vision_server import KEY, FakeVisionServer, serve
from tests.fakes import FakeFileLocator, FakePageRenderer, FakeVisionModel
from tests.pdfs import make_pinout_pdf

BOX = [0.1, 0.1, 0.5, 0.5]


def _client(
    tmp_path: Path,
    *,
    files: FakeFileLocator | None = None,
    renderer: FakePageRenderer | None = None,
    vision: FakeVisionModel | None = None,
) -> TestClient:
    use_case = AskAboutRegion(
        files=files or FakeFileLocator(tmp_path),
        renderer=renderer or FakePageRenderer(png=b"\x89PNG-crop", words="CLK 6"),
        vision=vision or FakeVisionModel(),
    )
    app = FastAPI()
    app.include_router(diagram_router(use_case), prefix="/api")
    return TestClient(app)


def _ask(client: TestClient, doc: UUID, **overrides: Any) -> Any:
    body: dict[str, Any] = {"page": 1, "bbox": BOX, "question": "which pin is CLK?"} | overrides
    return client.post(f"/api/documents/{doc}/regions/ask", json=body)


def test_a_valid_region_question_returns_the_answer_and_the_exact_crop(tmp_path: Path) -> None:
    doc = uuid4()
    response = _ask(_client(tmp_path), doc)
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "document_id": str(doc),
        "page": 1,
        "bbox": BOX,
        "answer": "Pin 6 is CLK.",
        "crop_png_base64": base64.b64encode(b"\x89PNG-crop").decode(),
        "region_text": "CLK 6",
        "source": "vision_model",
    }


@pytest.mark.parametrize(
    "overrides",
    [
        {"bbox": [-0.1, 0.1, 0.5, 0.5]},  # outside [0, 1]
        {"bbox": [0.1, 0.1, 1.2, 0.5]},
        {"bbox": [0.5, 0.1, 0.5, 0.5]},  # zero width
        {"bbox": [0.6, 0.1, 0.5, 0.5]},  # inverted x
        {"bbox": [0.1, 0.6, 0.5, 0.5]},  # inverted y
        {"bbox": [0.1, 0.1, 0.11, 0.11]},  # accidental click: area < 0.0005
        {"bbox": [0.1, 0.1, 0.5]},  # wrong length
        {"bbox": "0.1,0.1,0.5,0.5"},
        {"question": ""},
        {"question": "   "},
        {"question": "x" * 2001},
        {"page": 0},
        {"page": -1},
        {"page": "one"},
    ],
    ids=lambda o: str(sorted(o)[0]) + ":" + str(next(iter(o.values())))[:12],
)
def test_invalid_input_is_a_422(tmp_path: Path, overrides: dict[str, Any]) -> None:
    assert _ask(_client(tmp_path), uuid4(), **overrides).status_code == 422


def test_a_page_beyond_the_document_is_a_422(tmp_path: Path) -> None:
    client = _client(tmp_path, renderer=FakePageRenderer(page_count=3))
    assert _ask(client, uuid4(), page=4).status_code == 422
    assert _ask(client, uuid4(), page=3).status_code == 200


def test_unknown_document_is_404_and_a_document_that_is_not_ready_is_409(tmp_path: Path) -> None:
    gone, busy = uuid4(), uuid4()
    client = _client(tmp_path, files=FakeFileLocator(tmp_path, missing={gone}, not_ready={busy}))
    assert _ask(client, gone).status_code == 404
    assert _ask(client, busy).status_code == 409
    assert client.post("/api/documents/not-a-uuid/regions/ask", json={}).status_code == 422


def test_a_vision_failure_is_a_503_with_a_safe_message(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    vision = FakeVisionModel(
        error=VisionModelError("vision request to openai failed: X (HTTP 429)")
    )
    with caplog.at_level(logging.ERROR):
        response = _ask(_client(tmp_path, vision=vision), uuid4())
    assert response.status_code == 503
    assert response.json() == {"detail": UNAVAILABLE_MESSAGE}
    assert "HTTP 429" in caplog.text  # logged for the operator, never sent to the client


def test_provider_429_exhaustion_through_the_real_adapter_leaks_no_key_or_image(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    doc = uuid4()
    (tmp_path / f"{doc}.pdf").write_bytes(make_pinout_pdf())
    fake = FakeVisionServer(plan=[429] * 10)
    with serve(fake) as url:
        client_sdk = openai.OpenAI(base_url=url, api_key=KEY, timeout=10.0, max_retries=1)
        use_case = AskAboutRegion(
            files=FakeFileLocator(tmp_path),
            renderer=PdfiumRenderer(),
            vision=OpenAICompatVision(client_sdk, model="vision-test", provider="openai"),
        )
        app = FastAPI()
        app.include_router(diagram_router(use_case), prefix="/api")
        with caplog.at_level(logging.DEBUG):
            response = _ask(TestClient(app), doc, bbox=[0.1, 0.08, 0.35, 0.25])
    assert response.status_code == 503
    sent = fake.requests[0]["messages"][1]["content"][1]["image_url"]["url"].split(",", 1)[1]
    for text in (response.text, caplog.text):
        assert KEY not in text and sent[:40] not in text
    assert "data:image" not in response.text
