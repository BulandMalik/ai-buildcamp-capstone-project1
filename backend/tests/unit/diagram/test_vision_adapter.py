"""OpenAICompatVision against a fake OpenAI-compatible HTTP server (no network, no model)."""

from __future__ import annotations

import base64
from collections.abc import Iterator

import openai
import pytest

from procurement_app.bootstrap.model_endpoints import build_vision_model
from procurement_app.bootstrap.settings import Settings
from procurement_app.diagram.adapters.outbound.openai_compat.vision import (
    OpenAICompatVision,
)
from procurement_app.diagram.application.ports import VisionModelError
from procurement_app.shared import kpis
from tests.fake_vision_server import KEY, FakeVisionServer, serve
from tests.fakes import RecordingTelemetry

PNG = b"\x89PNG\r\n\x1a\n" + b"fake-image-bytes" * 50


@pytest.fixture
def server() -> Iterator[tuple[FakeVisionServer, str]]:
    fake = FakeVisionServer()
    with serve(fake) as url:
        yield fake, url


def vision(
    base_url: str, *, retries: int = 3, telemetry: RecordingTelemetry | None = None
) -> OpenAICompatVision:
    client = openai.OpenAI(base_url=base_url, api_key=KEY, timeout=10.0, max_retries=retries)
    return OpenAICompatVision(client, model="vision-test", provider="openai", telemetry=telemetry)


def test_the_crop_goes_out_as_a_png_data_url_with_grounding_rules(
    server: tuple[FakeVisionServer, str],
) -> None:
    fake, url = server
    answer = vision(url).ask(PNG, "which pin is CLK?", "Page 1. Text-layer words: CLK 6")
    assert answer == "Pin 6 is CLK."
    body = fake.requests[0]
    assert body["model"] == "vision-test"
    system, user = body["messages"]
    assert system["role"] == "system" and "never" in system["content"].lower()
    text_part, image_part = user["content"]
    assert "which pin is CLK?" in text_part["text"] and "CLK 6" in text_part["text"]
    data_url = image_part["image_url"]["url"]
    assert data_url.startswith("data:image/png;base64,")
    assert base64.b64decode(data_url.split(",", 1)[1]) == PNG


def test_calls_duration_and_tokens_are_recorded_as_the_vision_role(
    server: tuple[FakeVisionServer, str],
) -> None:
    _, url = server
    t = RecordingTelemetry()
    vision(url, telemetry=t).ask(PNG, "q", "ctx")
    assert t.labels_of(kpis.MODEL_CALLS) == [
        {"provider": "openai", "role": "vision", "outcome": "success"}
    ]
    assert t.labels_of(kpis.MODEL_DURATION) == [{"provider": "openai", "role": "vision"}]
    tokens = {
        labels["direction"]: value
        for name, value, labels in t.records
        if name == kpis.MODEL_TOKENS.name
    }
    assert tokens == {"input": 120, "output": 7}


def test_a_429_is_retried_with_backoff_then_succeeds(
    server: tuple[FakeVisionServer, str],
) -> None:
    fake, url = server
    fake.plan = [429, 429]
    assert vision(url).ask(PNG, "q", "ctx") == "Pin 6 is CLK."
    assert len(fake.requests) == 3


def test_exhausted_retries_raise_a_key_safe_error_and_count_a_failure(
    server: tuple[FakeVisionServer, str],
) -> None:
    fake, url = server
    fake.plan = [429] * 10
    t = RecordingTelemetry()
    with pytest.raises(VisionModelError) as caught:
        vision(url, retries=1, telemetry=t).ask(PNG, "q", "ctx")
    message = str(caught.value)
    assert "429" in message and "openai" in message
    assert KEY not in message and "base64" not in message
    assert caught.value.__cause__ is None and caught.value.__suppress_context__
    assert t.labels_of(kpis.MODEL_CALLS) == [
        {
            "provider": "openai",
            "role": "vision",
            "outcome": "failure",
            "error_type": "VisionModelError",
        }
    ]


@pytest.mark.parametrize("status", [401, 500])
def test_provider_errors_never_echo_the_key_or_the_image(
    server: tuple[FakeVisionServer, str], status: int
) -> None:
    fake, url = server
    fake.plan = [status]
    with pytest.raises(VisionModelError) as caught:
        vision(url, retries=0).ask(PNG, "q", "ctx")
    shown = str(caught.value) + repr(caught.value)
    assert f"HTTP {status}" in shown
    assert KEY not in shown and "base64" not in shown and "boom" not in shown


@pytest.mark.parametrize("reply", [None, "", "   "])
def test_an_empty_answer_is_an_error(
    server: tuple[FakeVisionServer, str], reply: str | None
) -> None:
    fake, url = server
    fake.reply = reply
    with pytest.raises(VisionModelError, match="no answer"):
        vision(url).ask(PNG, "q", "ctx")


def test_build_vision_model_uses_the_llm_provider_and_vision_model_setting() -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="ollama",
        embedding_provider="ollama",
        vision_model="qwen3-vl:8b",
    )
    adapter = build_vision_model(settings, RecordingTelemetry())
    assert isinstance(adapter, OpenAICompatVision)
    assert adapter._model == "qwen3-vl:8b" and adapter._provider == "ollama"
