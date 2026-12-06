"""The LangChain adapter behind the workflow engine's `ChatModel` port."""

from __future__ import annotations

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from procurement_app.qa.adapters.outbound.langchain_chat_model import LangChainChatModel
from procurement_app.qa.application.ports import ChatModel
from procurement_app.qa.domain.models import ChatMessage
from procurement_app.shared.telemetry import bind_app_tid
from tests.scripted_llm import ScriptedChatModel


def test_satisfies_the_chat_model_port_and_streams_the_reply() -> None:
    llm = ScriptedChatModel(replies=[AIMessage(content="VDD max is 3.47 V [1].")])
    model = LangChainChatModel(llm)
    _: ChatModel = model  # static check
    tokens = list(model.stream([ChatMessage("system", "rules"), ChatMessage("user", "Max VDD?")]))
    assert "".join(tokens) == "VDD max is 3.47 V [1]."


def test_messages_keep_their_roles_when_sent_to_the_model() -> None:
    llm = ScriptedChatModel(replies=[AIMessage(content="ok")])
    list(
        LangChainChatModel(llm).stream(
            [
                ChatMessage("system", "rules"),
                ChatMessage("user", "first"),
                ChatMessage("assistant", "answer [1]"),
                ChatMessage("user", "second"),
            ]
        )
    )
    sent = llm.seen[0]
    assert [type(m) for m in sent] == [SystemMessage, HumanMessage, AIMessage, HumanMessage]
    assert sent[2].content == "answer [1]"


def test_callbacks_receive_the_app_tid_of_the_request() -> None:
    seen: list[str] = []

    def callbacks_for(app_tid: str) -> list[BaseCallbackHandler]:
        seen.append(app_tid)
        return []

    tid = "4bf92f3577b34da6a3ce929d0e0e4736"
    llm = ScriptedChatModel(replies=[AIMessage(content="ok")])
    with bind_app_tid(tid):
        list(LangChainChatModel(llm, callbacks_for).stream([ChatMessage("user", "hi")]))
    assert seen == [tid]
