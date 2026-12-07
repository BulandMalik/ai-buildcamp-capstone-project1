"""Resolve a ModelProvider to an OpenAI-compatible endpoint.

Ollama, OpenAI, Azure OpenAI (v1 API) and servers like vLLM or llama.cpp all speak
the OpenAI API, so one adapter per port (built on the `openai` SDK, phase 3/4)
covers every provider; only the endpoint differs. Bootstrap builds the client and
injects it into the adapters, so no context needs to know which provider is used.
"""

from __future__ import annotations

# dataclass builds __init__, __eq__ and __repr__ from the annotated fields.
# field() lets one field opt out of the default behavior (used for the API key below).
from dataclasses import dataclass, field

# The OpenAI SDK client: one class talks to Azure OpenAI (v1 API), OpenAI and Ollama.
import openai

# ModelProvider is the enum of supported providers (Azure OpenAI, OpenAI, Ollama).
# Settings holds the validated configuration for each of them.
from procurement_app.bootstrap.settings import ModelProvider, Settings

# Adapters for the model ports; bootstrap is allowed to know concrete adapters.
from procurement_app.diagram.adapters.outbound.openai_compat.vision import OpenAICompatVision
from procurement_app.library.adapters.outbound.openai_compat.embedder import (
    OpenAICompatEmbedder,
)
from procurement_app.shared.telemetry import Telemetry

# The SDK retries 429 and transient errors this many times with exponential backoff.
MODEL_MAX_RETRIES = 3


# Where to send model requests and how to authenticate: the provider, its base URL and the
# API key. Immutable (frozen), so it cannot change after it is resolved.
@dataclass(frozen=True, slots=True)
class ModelEndpoint:
    provider: ModelProvider
    # Base URL of an OpenAI-compatible API, for example http://localhost:11434/v1 for Ollama.
    base_url: str
    # repr=False keeps the key out of the object's printed form, so it cannot leak into
    # logs, tracebacks or test output.
    api_key: str = field(repr=False)  # never printed in logs or reprs

    # True when requests leave this machine (OpenAI or Azure OpenAI), False for local Ollama.
    @property
    def is_external(self) -> bool:
        return self.provider is not ModelProvider.OLLAMA


# Turns the chosen provider into one ModelEndpoint. Everything downstream (chat model,
# embedder, vision model) only sees a base URL and a key, never provider-specific code.
def resolve_endpoint(provider: ModelProvider, settings: Settings) -> ModelEndpoint:
    """Settings has already validated that required keys exist for `provider`."""
    # Local Ollama: its OpenAI-compatible API lives under /v1. rstrip("/") avoids a double
    # slash if the configured URL already ends with one.
    if provider is ModelProvider.OLLAMA:
        # Ollama ignores the key, but the OpenAI SDK requires a non-empty one.
        return ModelEndpoint(provider, f"{settings.ollama_base_url.rstrip('/')}/v1", "ollama")
    # Azure OpenAI: the v1 API path is /openai/v1/ under the resource endpoint. The key is a
    # pydantic SecretStr, so get_secret_value() unwraps it here, at the last moment.
    if provider is ModelProvider.AZURE_OPENAI:
        # The assert tells mypy these optional values are set (Settings already checked).
        assert settings.azure_openai_endpoint and settings.azure_openai_api_key  # noqa: S101
        return ModelEndpoint(
            provider,
            f"{settings.azure_openai_endpoint.rstrip('/')}/openai/v1/",
            settings.azure_openai_api_key.get_secret_value(),
        )
    # Default case: OpenAI. The base URL is configurable (for example, a proxy or gateway).
    assert settings.openai_api_key is not None  # noqa: S101
    return ModelEndpoint(
        provider, settings.openai_base_url.rstrip("/"), settings.openai_api_key.get_secret_value()
    )


def build_client(endpoint: ModelEndpoint, settings: Settings) -> openai.OpenAI:
    """An OpenAI SDK client for `endpoint`, with the configured timeout and retries."""
    return openai.OpenAI(
        base_url=endpoint.base_url,
        api_key=endpoint.api_key,
        timeout=settings.model_timeout_s,
        max_retries=MODEL_MAX_RETRIES,
    )


def sends_dimensions(provider: ModelProvider, model: str) -> bool:
    """Whether to pass `dimensions` on embedding calls: text-embedding-3 models and Azure
    deployments (named freely, but created from those models) take it; local models such as
    qwen3-embedding may reject it."""
    return provider is ModelProvider.AZURE_OPENAI or "text-embedding-3" in model


def build_embedder(settings: Settings, telemetry: Telemetry) -> OpenAICompatEmbedder:
    provider = settings.embedding_provider
    return OpenAICompatEmbedder(
        build_client(resolve_endpoint(provider, settings), settings),
        model=settings.embedding_model,
        dimension=settings.embedding_dim,
        provider=provider.value,
        send_dimensions=sends_dimensions(provider, settings.embedding_model),
        telemetry=telemetry,
    )


def build_vision_model(settings: Settings, telemetry: Telemetry) -> OpenAICompatVision:
    """The vision model of diagram mode: `PROCUREMENT_VISION_MODEL` on the LLM provider."""
    provider = settings.llm_provider
    return OpenAICompatVision(
        build_client(resolve_endpoint(provider, settings), settings),
        model=settings.vision_model,
        provider=provider.value,
        telemetry=telemetry,
    )
