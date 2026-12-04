"""The assistant as a LangGraph state graph (adapter for the `Assistant` port).

    START -> scope_guard -> refuse ----------------------------> END
                        \\-> agent <-> tools   (at most N rounds)
                              \\-> finalize --------------------> END

LangGraph only orchestrates. The rules live in plain code that is tested without it:
scope decisions (`ScopeClassifier`), prompts (qa/application/prompts.py), and the final
gate `finalize_answer()` (qa/domain/models.py). Tools are thin calls into other
contexts' published use cases, always limited to the documents the user selected.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from typing import Annotated, Any, TypedDict

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.messages.tool import ToolCall
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from procurement_app.qa.application.ports import (
    AssistantEvent,
    AssistantRequest,
    DocumentCatalog,
    FinalEvent,
    PassageSearch,
    RegionQuestionAnswerer,
    ScopeClassifier,
    StepEvent,
    TokenEvent,
)
from procurement_app.qa.application.prompts import SYSTEM_PROMPT, format_sources
from procurement_app.qa.domain.models import (
    Answer,
    AnswerKind,
    ChatMessage,
    finalize_answer,
    refuse,
)
from procurement_app.qa.domain.scope import NOT_FOUND_MESSAGE, ScopeDecision
from procurement_app.shared import kpis
from procurement_app.shared.kernel import ContentSource, Passage, Provenance
from procurement_app.shared.telemetry import (
    NoopTelemetry,
    Telemetry,
    current_or_new_app_tid,
    measured,
)

OUT_OF_SCOPE_REPLY = "OUT_OF_SCOPE"
ENGINE = "agent"
CallbacksFor = Callable[[str], Sequence[BaseCallbackHandler]]


def _no_callbacks(app_tid: str) -> Sequence[BaseCallbackHandler]:
    return ()


SEARCH_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "search_datasheets",
        "description": (
            "Search the selected datasheets (text, tables and figure descriptions). "
            "Returns numbered sources; cite them as [n]."
        ),
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "maxLength": 300}},
            "required": ["query"],
        },
    },
}
LIST_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "list_documents",
        "description": "List the selected datasheets with title, revision and page count.",
        "parameters": {"type": "object", "properties": {}},
    },
}
REGION_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "ask_about_selected_region",
        "description": (
            "Ask the vision model about the figure or table region the user selected. "
            "Returns one numbered, approximate source."
        ),
        "parameters": {
            "type": "object",
            "properties": {"question": {"type": "string", "maxLength": 500}},
            "required": ["question"],
        },
    },
}

TOOL_NAMES = frozenset(spec["function"]["name"] for spec in (SEARCH_TOOL, LIST_TOOL, REGION_TOOL))

STEP_LABELS = {
    "scope_guard": "Checking the question is in scope",
    "agent": "Thinking",
    "tools": "Reading the datasheets",
    "finalize": "Checking citations",
    "refuse": "Out of scope",
}


class _State(TypedDict, total=False):
    request: AssistantRequest
    messages: Annotated[list[AnyMessage], add_messages]
    decision: ScopeDecision
    sources: list[Passage]
    tool_rounds: int
    answer: Answer


def _text(message: BaseMessage) -> str:
    return message.text if isinstance(message.text, str) else str(message.content)


def _to_lc(message: ChatMessage) -> AnyMessage:
    if message.role == "assistant":
        return AIMessage(content=message.content)
    return HumanMessage(content=message.content)


class LangGraphAssistant:
    def __init__(
        self,
        *,
        llm: BaseChatModel,
        scope: ScopeClassifier,
        passages: PassageSearch,
        catalog: DocumentCatalog,
        regions: RegionQuestionAnswerer | None = None,
        top_k: int = 8,
        max_tool_rounds: int = 4,
        telemetry: Telemetry | None = None,
        callbacks_for: CallbacksFor = _no_callbacks,
    ) -> None:
        self._llm = llm
        self._scope = scope
        self._passages = passages
        self._catalog = catalog
        self._regions = regions
        self._top_k = top_k
        self._max_rounds = max_tool_rounds
        self._t = telemetry or NoopTelemetry()
        self._callbacks_for = callbacks_for
        self.graph = self._build()

    # ---- Assistant port ---------------------------------------------------------

    def run(self, request: AssistantRequest) -> FinalEvent:
        with measured(self._t, kpis.QUESTIONS, kpis.QUESTION_DURATION, engine=ENGINE) as m:
            state = self.graph.invoke(self._initial(request), self._config())
            m.outcome = state["answer"].kind.value
        return FinalEvent(answer=state["answer"], sources=tuple(state.get("sources", [])))

    def stream(self, request: AssistantRequest) -> Iterator[AssistantEvent]:
        with measured(self._t, kpis.QUESTIONS, kpis.QUESTION_DURATION, engine=ENGINE) as m:
            for event in self._stream(request):
                if isinstance(event, FinalEvent):
                    m.outcome = event.answer.kind.value
                yield event

    def _stream(self, request: AssistantRequest) -> Iterator[AssistantEvent]:
        final: Answer | None = None
        sources: list[Passage] = []
        for mode, chunk in self.graph.stream(
            self._initial(request), self._config(), stream_mode=["updates", "messages"]
        ):
            if mode == "messages":
                message, meta = chunk
                # Streaming models send AIMessageChunks; others one AIMessage.
                is_agent = meta.get("langgraph_node") == "agent"
                if is_agent and isinstance(message, AIMessage) and (text := _text(message)):
                    yield TokenEvent(text)
                continue
            for node, update in chunk.items():
                yield StepEvent(STEP_LABELS.get(node, node))
                if update and "answer" in update:
                    final = update["answer"]
                if update and "sources" in update:
                    sources = update["sources"]
        assert final is not None, "graph ended without an answer"  # noqa: S101
        yield FinalEvent(answer=final, sources=tuple(sources))

    # ---- Graph ------------------------------------------------------------------

    def _build(self) -> Any:
        g = StateGraph(_State)
        g.add_node("scope_guard", self._guard)
        g.add_node("refuse", self._refuse)
        g.add_node("agent", self._agent)
        g.add_node("tools", self._tools)
        g.add_node("finalize", self._finalize)
        g.add_edge(START, "scope_guard")
        g.add_conditional_edges("scope_guard", self._after_guard, ["agent", "refuse"])
        g.add_conditional_edges("agent", self._after_agent, ["tools", "finalize"])
        g.add_edge("tools", "agent")
        g.add_edge("refuse", END)
        g.add_edge("finalize", END)
        return g.compile()

    def _initial(self, request: AssistantRequest) -> _State:
        question = request.question
        if request.region is not None:
            question += (
                f"\n\n(The user selected a region on page {request.region.page}. "
                "Use ask_about_selected_region for questions about it.)"
            )
        history = [_to_lc(m) for m in request.history]
        return {
            "request": request,
            "messages": [*history, HumanMessage(content=question)],
            "sources": [],
            "tool_rounds": 0,
        }

    def _config(self) -> RunnableConfig:
        app_tid = current_or_new_app_tid()  # bound by the HTTP middleware; new for scripts/evals
        return {
            "callbacks": list(self._callbacks_for(app_tid)),
            "recursion_limit": 2 * self._max_rounds + 6,
            "run_name": "procurement-assistant",
            "metadata": {"app_tid": app_tid, "langfuse_tags": ["assistant"]},
        }

    def _tool_specs(self, request: AssistantRequest) -> list[dict[str, Any]]:
        specs = [SEARCH_TOOL, LIST_TOOL]
        if request.region is not None and self._regions is not None:
            specs.append(REGION_TOOL)
        return specs

    # ---- Nodes ------------------------------------------------------------------

    def _guard(self, state: _State) -> _State:
        request = state["request"]
        decision = self._scope.classify(request.question, request.history)
        self._t.count(kpis.SCOPE, topic=decision.topic.value)
        return {"decision": decision}

    @staticmethod
    def _after_guard(state: _State) -> str:
        return "agent" if state["decision"].in_scope else "refuse"

    def _refuse(self, state: _State) -> _State:
        self._t.count(kpis.CITATION_GATE, result="refused")
        return {"answer": refuse()}

    def _agent(self, state: _State) -> _State:
        llm: Any = self._llm
        if state["tool_rounds"] < self._max_rounds:
            llm = self._llm.bind_tools(self._tool_specs(state["request"]))
        reply = llm.invoke([SystemMessage(content=SYSTEM_PROMPT), *state["messages"]])
        return {"messages": [reply]}

    def _after_agent(self, state: _State) -> str:
        last = state["messages"][-1]
        wants_tools = isinstance(last, AIMessage) and bool(last.tool_calls)
        return "tools" if wants_tools and state["tool_rounds"] < self._max_rounds else "finalize"

    def _tools(self, state: _State) -> _State:
        last = state["messages"][-1]
        assert isinstance(last, AIMessage)  # noqa: S101 - guaranteed by _after_agent
        sources = list(state["sources"])
        replies: list[AnyMessage] = []
        for call in last.tool_calls:
            content, found = self._execute(call, state["request"], len(sources) + 1)
            sources.extend(found)
            replies.append(ToolMessage(content=content, tool_call_id=call["id"] or ""))
        return {"messages": replies, "sources": sources, "tool_rounds": state["tool_rounds"] + 1}

    def _execute(
        self, call: ToolCall, request: AssistantRequest, first_number: int
    ) -> tuple[str, list[Passage]]:
        known = call["name"] in TOOL_NAMES
        with measured(self._t, kpis.TOOL_CALLS, tool=call["name"] if known else "unknown") as m:
            content, found = self._run_tool(call, request, first_number)
            if not known:
                m.outcome = "rejected"
        return content, found

    def _run_tool(
        self, call: ToolCall, request: AssistantRequest, first_number: int
    ) -> tuple[str, list[Passage]]:
        args = call["args"]
        if call["name"] == "search_datasheets":
            query = str(args.get("query", "")).strip()[:300] or request.question
            found = self._passages.search(query, request.document_ids, self._top_k)
            return format_sources(found, first_number), found
        if call["name"] == "list_documents":
            entries = self._catalog.list_ready(request.document_ids)
            lines = [
                f"- {e.title} (revision {e.revision or 'unknown'}, {e.page_count} pages)"
                for e in entries
            ]
            return "\n".join(lines) or "No ready documents selected.", []
        if call["name"] == "ask_about_selected_region" and request.region and self._regions:
            region = request.region
            question = str(args.get("question", "")).strip()[:500] or request.question
            text = self._regions.answer(region.document_id, region.page, region.bbox, question)
            passage = Passage(
                document_id=region.document_id,
                text=text,
                provenance=(Provenance(page=region.page, bbox=region.bbox),),
                section_path=("Selected region",),
                score=1.0,
                source=ContentSource.VISION_MODEL,
            )
            return format_sources([passage], first_number), [passage]
        return f"Unknown tool {call['name']!r}. Available: search_datasheets, list_documents.", []

    def _finalize(self, state: _State) -> _State:
        text = _text(state["messages"][-1]).strip()
        if text == OUT_OF_SCOPE_REPLY:
            answer = refuse()
        else:
            answer = finalize_answer(text, tuple(state["sources"]), state["decision"].topic)
        replaced = answer.kind is AnswerKind.NOT_FOUND and text != NOT_FOUND_MESSAGE
        result = {AnswerKind.REFUSED: "refused"}.get(
            answer.kind, "replaced" if replaced else "passed"
        )
        self._t.count(kpis.CITATION_GATE, result=result)
        return {"answer": answer}
