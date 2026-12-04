"""LangChain chat model for the assistant, from the same endpoint resolution as everything else.

`ChatOpenAI` with a base URL works for Azure OpenAI (v1 API), OpenAI and Ollama, so the
agent needs no provider-specific code either.
"""

from __future__ import annotations

# LangChain's OpenAI client: the chat model class the LangGraph agent calls.
from langchain_openai import ChatOpenAI

# Wraps a secret string so it is hidden in logs, reprs and error messages.
from pydantic import SecretStr

# Turns the chosen provider (Azure OpenAI, OpenAI, Ollama) into a base URL and API key.
from procurement_app.bootstrap.model_endpoints import resolve_endpoint

# Validated application settings, read from the environment and backend/.env.
from procurement_app.bootstrap.settings import Settings


# Builds the chat model for the assistant. Lives in bootstrap because it knows the concrete
# class (ChatOpenAI); the qa context only sees the chat model port.
# `temperature=0.0` by default: answers from datasheets should be repeatable, not creative.
def build_chat_model(settings: Settings, *, temperature: float = 0.0) -> ChatOpenAI:
    # Pick the endpoint and key for the configured provider.
    endpoint = resolve_endpoint(settings.llm_provider, settings)
    # One client for every provider: the same OpenAI-compatible API works for all three.
    return ChatOpenAI(
        # Model or deployment name from settings (a GPT model, or an Ollama model name).
        model=settings.chat_model,
        # Where requests go: Azure OpenAI, OpenAI or a local Ollama server.
        base_url=endpoint.base_url,
        # Wrapped in SecretStr so the key never shows up in logs or tracebacks.
        api_key=SecretStr(endpoint.api_key),
        temperature=temperature,
        # Upper limit per model call, so a hung provider can't block a request forever.
        timeout=settings.model_timeout_s,
        max_retries=3,  # backs off on 429 from Azure/OpenAI
    )
