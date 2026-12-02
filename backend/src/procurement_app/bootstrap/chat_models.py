"""LangChain chat model for the assistant, from the same endpoint resolution as everything else.

`ChatOpenAI` with a base URL works for Azure OpenAI (v1 API), OpenAI and Ollama, so the
agent needs no provider-specific code either.
"""

from __future__ import annotations

from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from procurement_app.bootstrap.model_endpoints import resolve_endpoint
from procurement_app.bootstrap.settings import Settings


def build_chat_model(settings: Settings, *, temperature: float = 0.0) -> ChatOpenAI:
    endpoint = resolve_endpoint(settings.llm_provider, settings)
    return ChatOpenAI(
        model=settings.chat_model,
        base_url=endpoint.base_url,
        api_key=SecretStr(endpoint.api_key),
        temperature=temperature,
        timeout=settings.model_timeout_s,
        max_retries=3,  # backs off on 429 from Azure/OpenAI
    )
