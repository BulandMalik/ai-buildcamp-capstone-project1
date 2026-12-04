"""`ScopeClassifier` backed by a chat model with structured output."""

from __future__ import annotations

from collections.abc import Sequence

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from procurement_app.qa.application.prompts import SCOPE_PROMPT
from procurement_app.qa.domain.models import ChatMessage
from procurement_app.qa.domain.scope import ScopeDecision, Topic

HISTORY_TURNS = 4  # enough to resolve follow-ups like "and the max?"


class ScopeVerdict(BaseModel):
    """Topic of the user's latest question."""

    topic: Topic
    reason: str = Field(min_length=1, max_length=300)


class LlmScopeClassifier:
    def __init__(self, llm: BaseChatModel) -> None:
        self._classify = llm.with_structured_output(ScopeVerdict)

    def classify(self, question: str, history: Sequence[ChatMessage]) -> ScopeDecision:
        messages: list[BaseMessage] = [SystemMessage(content=SCOPE_PROMPT)]
        for m in history[-HISTORY_TURNS:]:
            cls = AIMessage if m.role == "assistant" else HumanMessage
            messages.append(cls(content=m.content))
        messages.append(HumanMessage(content=question))
        verdict = self._classify.invoke(messages)
        assert isinstance(verdict, ScopeVerdict)  # noqa: S101 - guaranteed by the schema
        return ScopeDecision(topic=verdict.topic, reason=verdict.reason)
