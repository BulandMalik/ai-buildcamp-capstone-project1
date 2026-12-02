"""Resolve a ModelProvider to an OpenAI-compatible endpoint.

Ollama, OpenAI, Azure OpenAI (v1 API) and servers like vLLM or llama.cpp all speak
the OpenAI API, so one adapter per port (built on the `openai` SDK, phase 3/4)
covers every provider; only the endpoint differs. Bootstrap builds the client and
injects it into the adapters, so no context needs to know which provider is used.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from procurement_app.bootstrap.settings import ModelProvider, Settings


@dataclass(frozen=True, slots=True)
class ModelEndpoint:
    provider: ModelProvider
    base_url: str
    api_key: str = field(repr=False)  # never printed in logs or reprs

    @property
    def is_external(self) -> bool:
        return self.provider is not ModelProvider.OLLAMA


def resolve_endpoint(provider: ModelProvider, settings: Settings) -> ModelEndpoint:
    """Settings has already validated that required keys exist for `provider`."""
    if provider is ModelProvider.OLLAMA:
        # Ollama ignores the key, but the OpenAI SDK requires a non-empty one.
        return ModelEndpoint(provider, f"{settings.ollama_base_url.rstrip('/')}/v1", "ollama")
    if provider is ModelProvider.AZURE_OPENAI:
        assert settings.azure_openai_endpoint and settings.azure_openai_api_key  # noqa: S101
        return ModelEndpoint(
            provider,
            f"{settings.azure_openai_endpoint.rstrip('/')}/openai/v1/",
            settings.azure_openai_api_key.get_secret_value(),
        )
    assert settings.openai_api_key is not None  # noqa: S101
    return ModelEndpoint(
        provider, settings.openai_base_url.rstrip("/"), settings.openai_api_key.get_secret_value()
    )
