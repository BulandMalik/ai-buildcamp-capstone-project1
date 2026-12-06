"""OpenAICompatEmbedder against a fake OpenAI-compatible HTTP server (no network, no model)."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import openai
import pytest

from procurement_app.bootstrap.model_endpoints import (
    build_client,
    build_embedder,
    resolve_endpoint,
    sends_dimensions,
)
from procurement_app.bootstrap.settings import ModelProvider, Settings
from procurement_app.library.adapters.outbound.openai_compat.embedder import (
    BATCH_SIZE,
    EmbeddingError,
    OpenAICompatEmbedder,
)
from procurement_app.shared import kpis
from tests.fakes import RecordingTelemetry

KEY = "sk-test-secret-key"
DIM = 8


@dataclass
class FakeOpenAI:
    """Programmable `/v1/embeddings`: `plan` holds the status codes to answer with, in
    order (default 200); a 200 answers with deterministic vectors."""

    dim: int = DIM
    plan: list[int] = field(default_factory=list)
    reverse: bool = False  # answer in the wrong order, relying on `index`
    drop_last: bool = False  # answer with one embedding too few
    delay_s: float = 0.0
    requests: list[dict[str, Any]] = field(default_factory=list)
    headers: list[dict[str, str]] = field(default_factory=list)

    def vector(self, text: str) -> list[float]:
        return [float(len(text)), *[float(ord(c) % 7) for c in text[: self.dim - 1].ljust(7)]]

    def answer(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        status = self.plan.pop(0) if self.plan else 200
        if status == 429:
            return 429, {"error": {"message": "rate limited", "type": "rate_limit"}}
        if status == 401:
            return 401, {"error": {"message": f"Incorrect API key provided: {KEY}"}}
        if status != 200:
            return status, {"error": {"message": "boom"}}
        texts: list[str] = body["input"]
        data = [
            {"object": "embedding", "index": i, "embedding": self.vector(t)}
            for i, t in enumerate(texts)
        ]
        if self.reverse:
            data.reverse()
        if self.drop_last:
            data.pop()
        tokens = sum(len(t.split()) for t in texts)
        return 200, {
            "object": "list",
            "model": body["model"],
            "data": data,
            "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
        }


@pytest.fixture
def server() -> Iterator[tuple[FakeOpenAI, str]]:
    fake = FakeOpenAI()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            fake.requests.append(body)
            fake.headers.append({k.lower(): v for k, v in self.headers.items()})
            if fake.delay_s:
                time.sleep(fake.delay_s)
            status, payload = fake.answer(body)
            raw = json.dumps(payload).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                if status == 429:
                    self.send_header("retry-after-ms", "5")
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):  # the client gave up (timeout)
                pass

        def log_message(self, format: str, *args: object) -> None:
            return None

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=lambda: httpd.serve_forever(poll_interval=0.01), daemon=True)
    thread.start()
    yield fake, f"http://127.0.0.1:{httpd.server_port}/v1"
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)


def embedder(
    base_url: str,
    *,
    send_dimensions: bool | None = None,
    retries: int = 3,
    timeout: float = 10.0,
    model: str = "text-embedding-3-small",
    telemetry: RecordingTelemetry | None = None,
) -> OpenAICompatEmbedder:
    client = openai.OpenAI(base_url=base_url, api_key=KEY, timeout=timeout, max_retries=retries)
    return OpenAICompatEmbedder(
        client,
        model=model,
        dimension=DIM,
        provider="openai",
        send_dimensions=send_dimensions,
        telemetry=telemetry,
    )


def test_texts_go_out_in_batches_of_64_and_keep_their_order(
    server: tuple[FakeOpenAI, str],
) -> None:
    fake, url = server
    texts = [f"text {i}" for i in range(150)]
    vectors = embedder(url).embed_documents(texts)

    assert [len(r["input"]) for r in fake.requests] == [64, 64, 22]
    assert BATCH_SIZE == 64
    assert vectors == [fake.vector(t) for t in texts]
    assert fake.headers[0]["authorization"] == f"Bearer {KEY}"


def test_an_empty_list_makes_no_request(server: tuple[FakeOpenAI, str]) -> None:
    fake, url = server
    assert embedder(url).embed_documents([]) == []
    assert fake.requests == []


def test_responses_are_put_back_in_request_order_using_their_index(
    server: tuple[FakeOpenAI, str],
) -> None:
    fake, url = server
    fake.reverse = True
    texts = ["a", "bb", "ccc"]
    assert embedder(url).embed_documents(texts) == [fake.vector(t) for t in texts]


def test_embed_query_returns_one_vector(server: tuple[FakeOpenAI, str]) -> None:
    fake, url = server
    assert embedder(url).embed_query("vdd") == fake.vector("vdd")
    assert fake.requests[0]["input"] == ["vdd"]


@pytest.mark.parametrize(
    ("send", "model", "expected"),
    [
        (None, "text-embedding-3-small", True),
        (None, "qwen3-embedding:0.6b", False),
        (True, "x", True),
    ],
)
def test_dimensions_are_sent_only_when_the_model_takes_them(
    server: tuple[FakeOpenAI, str], send: bool | None, model: str, expected: bool
) -> None:
    fake, url = server
    embedder(url, send_dimensions=send, model=model).embed_query("x")
    body = fake.requests[0]
    assert ("dimensions" in body) is expected
    if expected:
        assert body["dimensions"] == DIM
    assert body["model"] == model and body["encoding_format"] == "float"


def test_a_429_is_retried_with_backoff_and_then_succeeds(
    server: tuple[FakeOpenAI, str],
) -> None:
    fake, url = server
    fake.plan = [429, 429]
    t = RecordingTelemetry()
    assert embedder(url, telemetry=t).embed_query("vdd") == fake.vector("vdd")
    assert len(fake.requests) == 3
    assert t.labels_of(kpis.MODEL_CALLS) == [
        {"provider": "openai", "role": "embedding", "outcome": "success"}
    ]


def test_a_429_that_keeps_coming_fails_with_a_safe_error(
    server: tuple[FakeOpenAI, str],
) -> None:
    fake, url = server
    fake.plan = [429] * 5
    t = RecordingTelemetry()
    with pytest.raises(EmbeddingError, match=r"RateLimitError.*429"):
        embedder(url, retries=1, telemetry=t).embed_query("vdd")
    assert len(fake.requests) == 2  # one try plus one retry
    assert t.labels_of(kpis.MODEL_CALLS)[0]["outcome"] == "failure"
    assert t.labels_of(kpis.MODEL_CALLS)[0]["error_type"] == "EmbeddingError"
    assert t.labels_of(kpis.MODEL_TOKENS) == []


def test_a_timeout_is_an_embedding_error(server: tuple[FakeOpenAI, str]) -> None:
    fake, url = server
    fake.delay_s = 1.0
    with pytest.raises(EmbeddingError, match="APITimeoutError"):
        embedder(url, retries=0, timeout=0.2).embed_query("vdd")


def test_the_api_key_never_reaches_the_error_or_the_logs(
    server: tuple[FakeOpenAI, str], caplog: pytest.LogCaptureFixture
) -> None:
    fake, url = server
    fake.plan = [401]
    with caplog.at_level(logging.DEBUG), pytest.raises(EmbeddingError) as raised:
        embedder(url).embed_query("vdd")
    assert KEY not in str(raised.value) and KEY not in repr(raised.value)
    assert "AuthenticationError" in str(raised.value) and "401" in str(raised.value)
    assert raised.value.__cause__ is None and raised.value.__suppress_context__
    assert KEY not in caplog.text


def test_a_wrong_vector_length_is_rejected_without_leaking_input(
    server: tuple[FakeOpenAI, str],
) -> None:
    _, url = server
    client = openai.OpenAI(base_url=url, api_key=KEY, max_retries=0)
    wrong = OpenAICompatEmbedder(
        client, model="m", dimension=DIM + 1, provider="openai", send_dimensions=False
    )
    with pytest.raises(EmbeddingError, match=f"{DIM + 1} dimensions, got {DIM}") as raised:
        wrong.embed_query("secret datasheet text")
    assert "secret datasheet text" not in str(raised.value)


def test_a_missing_embedding_is_rejected(server: tuple[FakeOpenAI, str]) -> None:
    fake, url = server
    fake.drop_last = True
    with pytest.raises(EmbeddingError, match="expected 3 embeddings, got 2"):
        embedder(url).embed_documents(["a", "b", "c"])


def test_model_kpis_count_calls_time_and_tokens(server: tuple[FakeOpenAI, str]) -> None:
    fake, url = server
    t = RecordingTelemetry()
    embedder(url, telemetry=t).embed_documents(["one two", "three"] * 40)  # two batches

    assert len(t.labels_of(kpis.MODEL_CALLS)) == 2
    assert len(t.labels_of(kpis.MODEL_DURATION)) == 2
    assert t.labels_of(kpis.MODEL_DURATION)[0] == {"provider": "openai", "role": "embedding"}
    tokens = [v for n, v, _ in t.records if n == kpis.MODEL_TOKENS.name]
    assert sum(tokens) == 120 and len(fake.requests) == 2
    assert t.labels_of(kpis.MODEL_TOKENS)[0] == {
        "provider": "openai",
        "role": "embedding",
        "direction": "input",
    }


def test_the_embedder_describes_its_model_and_validates_its_arguments() -> None:
    client = openai.OpenAI(base_url="http://127.0.0.1:9/v1", api_key=KEY)
    e = OpenAICompatEmbedder(client, model="m", dimension=4, provider="ollama")
    assert (e.model_name, e.dimension) == ("m", 4)
    for dimension, batch_size in ((0, 64), (4, 65), (4, 0)):
        with pytest.raises(ValueError, match="dimension must be"):
            OpenAICompatEmbedder(
                client, model="m", dimension=dimension, provider="ollama", batch_size=batch_size
            )


# ---------------------------------------------------------------- bootstrap helpers


def _settings(monkeypatch: pytest.MonkeyPatch, **env: str) -> Settings:
    for k, v in env.items():
        monkeypatch.setenv(f"PROCUREMENT_{k.upper()}", v)
    return Settings(_env_file=None)


def test_dimensions_follow_the_provider_and_model() -> None:
    assert sends_dimensions(ModelProvider.OPENAI, "text-embedding-3-large")
    assert sends_dimensions(ModelProvider.AZURE_OPENAI, "embedding")
    assert not sends_dimensions(ModelProvider.OLLAMA, "qwen3-embedding:0.6b")
    assert not sends_dimensions(ModelProvider.OPENAI, "text-embedding-ada-002")


def test_the_client_gets_the_timeout_retries_and_endpoint_from_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s = _settings(monkeypatch, model_timeout_s="33")
    client = build_client(resolve_endpoint(s.embedding_provider, s), s)
    assert client.max_retries == 3 and client.timeout == 33
    assert str(client.base_url) == "http://localhost:11434/v1/"


def test_build_embedder_reads_model_and_dimension_from_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s = _settings(monkeypatch, embedding_model="qwen3-embedding:0.6b", embedding_dim="1024")
    e = build_embedder(s, RecordingTelemetry())
    assert (e.model_name, e.dimension) == ("qwen3-embedding:0.6b", 1024)
