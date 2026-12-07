"""VisionModel on any OpenAI-compatible `/chat/completions` endpoint that accepts images.

Like the embedder, one class serves Azure OpenAI, OpenAI and Ollama: bootstrap builds the
`openai.OpenAI` client (base URL, key, timeout, retries with backoff on 429) and injects it.
The PNG crop goes out as a `data:image/png;base64,...` URL.

Exceptions raised here never carry the SDK's message (it can echo request details, and the
base64 image is large) and the SDK's exception is not chained: only the provider, the error
class and the HTTP status are kept, so neither the API key nor image data can reach a log.
"""

from __future__ import annotations

import base64

import openai

from procurement_app.diagram.application.ports import VisionModelError
from procurement_app.diagram.application.prompts import VISION_SYSTEM_PROMPT
from procurement_app.shared import kpis
from procurement_app.shared.telemetry import NoopTelemetry, Telemetry, measured

ROLE = "vision"


class OpenAICompatVision:
    def __init__(
        self,
        client: openai.OpenAI,
        *,
        model: str,
        provider: str,
        telemetry: Telemetry | None = None,
    ) -> None:
        self._client = client
        self._model = model
        self._provider = provider
        self._t = telemetry or NoopTelemetry()

    def ask(self, image_png: bytes, question: str, context: str) -> str:
        data_url = "data:image/png;base64," + base64.b64encode(image_png).decode("ascii")
        messages: list[openai.types.chat.ChatCompletionMessageParam] = [
            {"role": "system", "content": VISION_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f"{context}\n\nQuestion: {question}"},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            },
        ]
        with measured(
            self._t, kpis.MODEL_CALLS, kpis.MODEL_DURATION, provider=self._provider, role=ROLE
        ):
            response = self._request(messages)
            text = self._text(response)
        self._count_tokens(response)
        return text

    def _request(
        self, messages: list[openai.types.chat.ChatCompletionMessageParam]
    ) -> openai.types.chat.ChatCompletion:
        try:
            return self._client.chat.completions.create(model=self._model, messages=messages)
        except openai.OpenAIError as exc:
            status = getattr(exc, "status_code", None)
            detail = f" (HTTP {status})" if isinstance(status, int) else ""
            raise VisionModelError(
                f"vision request to {self._provider} failed: {type(exc).__name__}{detail}"
            ) from None

    def _text(self, response: openai.types.chat.ChatCompletion) -> str:
        content = response.choices[0].message.content if response.choices else None
        if not content or not content.strip():
            raise VisionModelError(f"vision model at {self._provider} returned no answer")
        return content.strip()

    def _count_tokens(self, response: openai.types.chat.ChatCompletion) -> None:
        usage = response.usage
        if usage is None:
            return
        for direction, tokens in (
            ("input", usage.prompt_tokens),
            ("output", usage.completion_tokens),
        ):
            if isinstance(tokens, int) and tokens > 0:
                self._t.count(
                    kpis.MODEL_TOKENS,
                    tokens,
                    provider=self._provider,
                    role=ROLE,
                    direction=direction,
                )
