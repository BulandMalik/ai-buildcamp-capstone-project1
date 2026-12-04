from __future__ import annotations

import pytest
from langchain_core.callbacks import BaseCallbackHandler
from pydantic import ValidationError

from procurement_app.bootstrap.chat_models import build_chat_model
from procurement_app.bootstrap.observability import TraceCallbacks, redact_secrets
from procurement_app.bootstrap.settings import QaEngine, Settings


def test_assistant_defaults() -> None:
    s = Settings()
    assert s.qa_engine is QaEngine.AGENT
    assert s.agent_max_tool_rounds == 4
    assert not s.langfuse_enabled
    assert TraceCallbacks(s)("a" * 32) == []


def test_langfuse_needs_keys() -> None:
    with pytest.raises(ValidationError, match="LANGFUSE_PUBLIC_KEY"):
        Settings(langfuse_enabled=True)


def test_langfuse_callback_built_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROCUREMENT_LANGFUSE_SECRET_KEY", "sk-lf-test")
    s = Settings(
        langfuse_enabled=True,
        langfuse_public_key="pk-lf-test",
        langfuse_base_url="http://127.0.0.1:9",
    )
    marker = BaseCallbackHandler()
    callbacks = TraceCallbacks(s, [marker])("ab" * 16)
    assert len(callbacks) == 2
    assert type(callbacks[0]).__name__ == "LangchainCallbackHandler"
    assert callbacks[1] is marker


def test_redact_secrets_recurses() -> None:
    data = {"a": "key sk-abcdefghijkl", "b": ["api_key=xyz", 3], "c": ("password: hunter2",)}
    assert redact_secrets(data=data) == {
        "a": "key [REDACTED]",
        "b": ["[REDACTED]", 3],
        "c": ["[REDACTED]"],
    }
    assert redact_secrets(data="VDD max 3.47 V") == "VDD max 3.47 V"


def test_chat_model_uses_resolved_endpoint() -> None:
    model = build_chat_model(Settings(chat_model="qwen3-vl:8b"))
    assert model.model_name == "qwen3-vl:8b"
    assert str(model.openai_api_base) == "http://localhost:11434/v1"
    assert model.temperature == 0.0
