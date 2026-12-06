"""Embedder on any OpenAI-compatible `/embeddings` endpoint.

One class serves Azure OpenAI, OpenAI and Ollama: bootstrap builds the `openai.OpenAI`
client (base URL, key, timeout, retries with backoff on 429 and transient errors) and
injects it, so this module never learns which provider it talks to. Texts go out in batches
of at most 64; every response is checked (count and vector length) before it is returned.

Exceptions raised here never carry the SDK's message, which could echo request details
(and the SDK's original exception is not chained): only the provider, the error class and
the HTTP status are kept, so neither the API key nor input text can reach a log.
"""

from __future__ import annotations

from collections.abc import Sequence

import openai
from openai.types import CreateEmbeddingResponse

from procurement_app.shared import kpis
from procurement_app.shared.telemetry import NoopTelemetry, Telemetry, measured

BATCH_SIZE = 64
ROLE = "embedding"


class EmbeddingError(RuntimeError):
    """The embedding endpoint failed or returned something unusable. The message is safe
    to log: it holds no API key and no input text."""


class OpenAICompatEmbedder:
    def __init__(
        self,
        client: openai.OpenAI,
        *,
        model: str,
        dimension: int,
        provider: str,
        send_dimensions: bool | None = None,
        telemetry: Telemetry | None = None,
        batch_size: int = BATCH_SIZE,
    ) -> None:
        if dimension < 1 or not 1 <= batch_size <= BATCH_SIZE:
            raise ValueError(f"dimension must be >= 1 and batch_size within 1..{BATCH_SIZE}")
        self._client = client
        self._model = model
        self._dimension = dimension
        self._provider = provider
        # Only text-embedding-3 models take `dimensions`; local models may reject it.
        self._send_dimensions = (
            "text-embedding-3" in model if send_dimensions is None else send_dimensions
        )
        self._t = telemetry or NoopTelemetry()
        self._batch_size = batch_size

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            vectors += self._embed(list(texts[start : start + self._batch_size]))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text])[0]

    def _embed(self, batch: list[str]) -> list[list[float]]:
        with measured(
            self._t,
            kpis.MODEL_CALLS,
            kpis.MODEL_DURATION,
            provider=self._provider,
            role=ROLE,
        ):
            response = self._request(batch)
            vectors = self._vectors(response, len(batch))
        usage = getattr(response, "usage", None)
        tokens = getattr(usage, "prompt_tokens", None)
        if isinstance(tokens, int) and tokens > 0:
            self._t.count(
                kpis.MODEL_TOKENS, tokens, provider=self._provider, role=ROLE, direction="input"
            )
        return vectors

    def _request(self, batch: list[str]) -> CreateEmbeddingResponse:
        try:
            if self._send_dimensions:
                return self._client.embeddings.create(
                    model=self._model,
                    input=batch,
                    dimensions=self._dimension,
                    encoding_format="float",
                )
            return self._client.embeddings.create(
                model=self._model, input=batch, encoding_format="float"
            )
        except openai.OpenAIError as exc:
            raise EmbeddingError(self._describe(exc)) from None

    def _vectors(self, response: CreateEmbeddingResponse, expected: int) -> list[list[float]]:
        data = sorted(response.data, key=lambda item: item.index)
        if len(data) != expected:
            raise EmbeddingError(f"expected {expected} embeddings, got {len(data)}")
        vectors = [list(item.embedding) for item in data]
        for vector in vectors:
            if len(vector) != self._dimension:
                raise EmbeddingError(
                    f"expected vectors of {self._dimension} dimensions, got {len(vector)}; "
                    "check PROCUREMENT_EMBEDDING_DIM and the embedding model"
                )
        return vectors

    def _describe(self, exc: openai.OpenAIError) -> str:
        status = getattr(exc, "status_code", None)
        detail = f" (HTTP {status})" if isinstance(status, int) else ""
        return f"embedding request to {self._provider} failed: {type(exc).__name__}{detail}"
