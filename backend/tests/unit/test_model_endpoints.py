from __future__ import annotations

import pytest
from pydantic import ValidationError

from procurement_app.bootstrap.model_endpoints import resolve_endpoint
from procurement_app.bootstrap.settings import ModelProvider, Settings


def _settings(monkeypatch: pytest.MonkeyPatch, **env: str) -> Settings:
    for k, v in env.items():
        monkeypatch.setenv(f"PROCUREMENT_{k.upper()}", v)
    return Settings(_env_file=None)


def test_ollama_is_local(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _settings(monkeypatch)  # conftest sets ollama for unit tests
    ep = resolve_endpoint(s.llm_provider, s)
    assert (ep.provider, ep.base_url, ep.is_external) == (
        ModelProvider.OLLAMA,
        "http://localhost:11434/v1",
        False,
    )


def test_external_provider_needs_explicit_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError, match="ALLOW_EXTERNAL_MODELS"):
        _settings(monkeypatch, llm_provider="openai", openai_api_key="sk-test")


def test_unused_provider_needs_no_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _settings(monkeypatch, embedding_provider="ollama")
    assert s.azure_openai_api_key is None


def test_openai(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _settings(
        monkeypatch, llm_provider="openai", openai_api_key="sk-test", allow_external_models="true"
    )
    ep = resolve_endpoint(s.llm_provider, s)
    assert ep.base_url == "https://api.openai.com/v1"
    assert ep.api_key == "sk-test" and ep.is_external
    assert "sk-test" not in repr(ep)
    assert "sk-test" not in repr(s)


def test_azure_uses_v1_endpoint_and_local_embeddings(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _settings(
        monkeypatch,
        llm_provider="azure_openai",
        azure_openai_endpoint="https://my-res.openai.azure.com/",
        azure_openai_api_key="az-key",
        allow_external_models="true",
    )
    chat = resolve_endpoint(s.llm_provider, s)
    assert chat.base_url == "https://my-res.openai.azure.com/openai/v1/"
    assert chat.api_key == "az-key"
    assert resolve_endpoint(s.embedding_provider, s).provider is ModelProvider.OLLAMA


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"llm_provider": "azure_openai"}, "AZURE_OPENAI_ENDPOINT"),
        ({"embedding_provider": "openai"}, "OPENAI_API_KEY"),
        ({"embedding_dim": "3072"}, "HNSW"),
    ],
)
def test_invalid_configs(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        _settings(monkeypatch, allow_external_models="true", **env)
