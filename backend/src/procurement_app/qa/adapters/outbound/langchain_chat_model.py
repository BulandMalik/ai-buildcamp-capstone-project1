"""`ChatModel` port backed by a LangChain chat model (the workflow engine's model call).

The agent calls the same kind of model through LangGraph; this adapter gives the workflow
engine a plain token stream with the same per-run tracing callbacks.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from procurement_app.qa.adapters.outbound.langgraph_assistant import CallbacksFor, no_callbacks
from procurement_app.qa.domain.models import ChatMessage
from procurement_app.shared.telemetry import current_or_new_app_tid


def _to_lc(message: ChatMessage) -> AnyMessage:
    if message.role == "system":
        return SystemMessage(content=message.content)
    if message.role == "assistant":
        return AIMessage(content=message.content)
    return HumanMessage(content=message.content)


class LangChainChatModel:
    """Implements `qa.application.ports.ChatModel`."""

    def __init__(self, llm: BaseChatModel, callbacks_for: CallbacksFor = no_callbacks) -> None:
        self._llm = llm
        self._callbacks_for = callbacks_for

    def stream(self, messages: Sequence[ChatMessage]) -> Iterator[str]:
        app_tid = current_or_new_app_tid()  # bound by the HTTP middleware; new for scripts
        config: RunnableConfig = {
            "callbacks": list(self._callbacks_for(app_tid)),
            "run_name": "procurement-workflow",
            "metadata": {"app_tid": app_tid, "langfuse_tags": ["workflow"]},
        }
        for chunk in self._llm.stream([_to_lc(m) for m in messages], config=config):
            if text := chunk.text:
                yield text
