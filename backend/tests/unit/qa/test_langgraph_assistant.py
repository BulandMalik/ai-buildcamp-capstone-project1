from __future__ import annotations

from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from procurement_app.diagram.application.ports import VisionModelError
from procurement_app.qa.adapters.outbound.langgraph_assistant import LangGraphAssistant
from procurement_app.qa.adapters.outbound.llm_scope_classifier import LlmScopeClassifier
from procurement_app.qa.application.ports import (
    Assistant,
    AssistantRequest,
    FinalEvent,
    LibraryEntry,
    SelectedRegion,
    StepEvent,
    TokenEvent,
)
from procurement_app.qa.application.prompts import SYSTEM_PROMPT, format_sources
from procurement_app.qa.domain.models import AnswerKind, ChatMessage
from procurement_app.qa.domain.scope import NOT_FOUND_MESSAGE, Topic
from procurement_app.shared.kernel import (
    BBox,
    ContentSource,
    DocumentNotFoundError,
    DocumentNotReadyError,
    PageOutOfRangeError,
)
from tests.conftest import make_passage
from tests.fakes import (
    FakeDocumentCatalog,
    FakePassageSearch,
    FakeRegionAnswerer,
    FakeScopeClassifier,
)
from tests.scripted_llm import ScriptedChatModel, tool_call


def _assistant(
    replies: list[AIMessage],
    topic: Topic = Topic.COMPONENT_SPECS,
    max_rounds: int = 4,
    **kw: object,
) -> tuple[LangGraphAssistant, ScriptedChatModel, FakePassageSearch]:
    llm = ScriptedChatModel(replies=replies)
    search = FakePassageSearch()
    assistant = LangGraphAssistant(
        llm=llm,
        scope=FakeScopeClassifier(topic=topic),
        passages=search,
        catalog=FakeDocumentCatalog(),
        max_tool_rounds=max_rounds,
        **kw,  # type: ignore[arg-type]
    )
    return assistant, llm, search


def test_satisfies_the_port() -> None:
    assistant, _, _ = _assistant([])
    port: Assistant = assistant
    assert port is assistant


def test_searches_then_answers_with_citations() -> None:
    assistant, llm, search = _assistant(
        [tool_call("search_datasheets", query="VDD max"), AIMessage(content="VDD max 3.47 V [1].")]
    )
    passage = make_passage()
    search.passages.append(passage)
    final = assistant.run(AssistantRequest("Max VDD?", (passage.document_id,)))
    assert final.answer.kind is AnswerKind.CITED
    assert final.answer.citations[0].page == 5
    assert final.sources == (passage,)
    assert isinstance(llm.seen[0][0], SystemMessage)
    assert llm.seen[0][0].content == SYSTEM_PROMPT
    tool_reply = llm.seen[1][-1]
    assert isinstance(tool_reply, ToolMessage)
    assert "[1] pages [5]" in str(tool_reply.content)


def test_search_is_limited_to_selected_documents() -> None:
    assistant, _, search = _assistant(
        [tool_call("search_datasheets", query="VDD"), AIMessage(content="VDD 3.47 V [1].")]
    )
    search.passages.append(make_passage())  # belongs to a document that is not selected
    final = assistant.run(AssistantRequest("Max VDD?", (uuid4(),)))
    assert final.answer.kind is AnswerKind.NOT_FOUND
    assert final.sources == ()


def test_out_of_scope_never_calls_the_model() -> None:
    assistant, llm, _ = _assistant([], topic=Topic.OUT_OF_SCOPE)
    final = assistant.run(AssistantRequest("Write a poem", (uuid4(),)))
    assert final.answer.kind is AnswerKind.REFUSED
    assert llm.seen == []


def test_model_can_refuse_too() -> None:
    assistant, _, _ = _assistant([AIMessage(content="OUT_OF_SCOPE")])
    assert assistant.run(AssistantRequest("hmm", (uuid4(),))).answer.kind is AnswerKind.REFUSED


def test_uncited_value_from_memory_is_replaced() -> None:
    assistant, _, _ = _assistant([AIMessage(content="The 1N5822 VF is 0.525 V.")])
    final = assistant.run(AssistantRequest("1N5822 VF?", (uuid4(),)))
    assert final.answer.kind is AnswerKind.NOT_FOUND


def test_tool_rounds_are_capped() -> None:
    loops = [tool_call("search_datasheets", call_id=f"c{i}", query="x") for i in range(2)]
    assistant, llm, _ = _assistant([*loops, AIMessage(content="Done [9].")], max_rounds=2)
    final = assistant.run(AssistantRequest("q", (uuid4(),)))
    assert final.answer.kind is AnswerKind.NOT_FOUND
    assert llm.bound_tools == [["search_datasheets", "list_documents"]] * 2  # 3rd call unbound


def test_numbers_continue_across_tool_calls() -> None:
    assistant, llm, search = _assistant(
        [
            tool_call("search_datasheets", call_id="a", query="VDD"),
            tool_call("search_datasheets", call_id="b", query="start-up"),
            AIMessage(content="VDD [1], start-up [2]."),
        ]
    )
    p = make_passage()
    search.passages.append(p)
    final = assistant.run(AssistantRequest("q", (p.document_id,)))
    assert "[2] pages [5]" in str(llm.seen[2][-1].content)
    assert [c.marker for c in final.answer.citations] == [1, 2]


def test_list_documents_and_unknown_tool() -> None:
    doc = uuid4()
    llm = ScriptedChatModel(
        replies=[
            tool_call("list_documents"),
            tool_call("delete_everything", call_id="c2"),
            AIMessage(content="Selected: ESD5581 Rev 10."),
        ]
    )
    catalog = FakeDocumentCatalog([LibraryEntry(doc, "ESD5581", "Rev 10", 9)])
    assistant = LangGraphAssistant(
        llm=llm,
        scope=FakeScopeClassifier(topic=Topic.LIBRARY),
        passages=FakePassageSearch(),
        catalog=catalog,
    )
    final = assistant.run(AssistantRequest("Which docs?", (doc,)))
    assert "ESD5581 (revision Rev 10, 9 pages)" in str(llm.seen[1][-1].content)
    assert "Unknown tool" in str(llm.seen[2][-1].content)
    assert final.answer.kind is AnswerKind.LIBRARY


def test_region_tool_only_in_diagram_mode_and_cited_as_approximate() -> None:
    doc = uuid4()
    regions = FakeRegionAnswerer()
    assistant, llm, _ = _assistant(
        [
            tool_call("ask_about_selected_region", question="VF at 1 A?"),
            AIMessage(content="About 0.55 V at 1 A [1] (approximate)."),
        ],
        regions=regions,
    )
    region = SelectedRegion(doc, 3, BBox(0.1, 0.1, 0.5, 0.5))
    final = assistant.run(AssistantRequest("VF at 1 A?", (doc,), region=region))
    assert "ask_about_selected_region" in llm.bound_tools[0]
    assert regions.asked == ["VF at 1 A?"]
    assert final.sources[0].source is ContentSource.VISION_MODEL
    assert final.answer.citations[0].page == 3
    assert "approximate" in str(llm.seen[1][-1].content)


def test_an_unreadable_region_becomes_a_tool_note_not_a_source() -> None:
    doc = uuid4()
    for error, wording in [
        (DocumentNotFoundError("secret-id"), "no longer available"),
        (DocumentNotReadyError("secret-id"), "not ready"),
        (PageOutOfRangeError("page 9 is outside 1..3"), "page does not exist"),
    ]:
        assistant, llm, _ = _assistant(
            [
                tool_call("ask_about_selected_region", question="VF?"),
                AIMessage(content=NOT_FOUND_MESSAGE),
            ],
            regions=FakeRegionAnswerer(error=error),
        )
        region = SelectedRegion(doc, 3, BBox(0.1, 0.1, 0.5, 0.5))
        final = assistant.run(AssistantRequest("VF?", (doc,), region=region))
        note = str(llm.seen[1][-1].content)
        assert wording in note and "secret-id" not in note
        assert final.sources == ()


def test_a_vision_provider_failure_is_not_swallowed() -> None:
    doc = uuid4()
    assistant, _, _ = _assistant(
        [tool_call("ask_about_selected_region", question="VF?")],
        regions=FakeRegionAnswerer(error=VisionModelError("vision request failed (HTTP 429)")),
    )
    region = SelectedRegion(doc, 3, BBox(0.1, 0.1, 0.5, 0.5))
    with pytest.raises(VisionModelError):
        assistant.run(AssistantRequest("VF?", (doc,), region=region))


def test_the_region_tool_is_not_offered_without_a_selected_region() -> None:
    doc = uuid4()
    assistant, llm, _ = _assistant(
        [AIMessage(content="OUT_OF_SCOPE")], regions=FakeRegionAnswerer()
    )
    assistant.run(AssistantRequest("hi", (doc,)))
    assert "ask_about_selected_region" not in llm.bound_tools[0]


def test_region_request_validation() -> None:
    doc, other = uuid4(), uuid4()
    box = BBox(0.1, 0.1, 0.5, 0.5)
    assert AssistantRequest("q", (doc,), region=SelectedRegion(doc, 1, box)).region is not None
    with pytest.raises(ValueError, match="one of the selected documents"):
        AssistantRequest("q", (doc,), region=SelectedRegion(other, 1, box))
    with pytest.raises(ValueError, match="too small"):
        SelectedRegion(doc, 1, BBox(0.1, 0.1, 0.11, 0.11))
    with pytest.raises(ValueError, match="page"):
        SelectedRegion(doc, 0, box)


def test_history_is_passed_to_the_model() -> None:
    assistant, llm, _ = _assistant([AIMessage(content="OUT_OF_SCOPE")])
    history = (ChatMessage("user", "Max VDD?"), ChatMessage("assistant", "3.47 V [1]"))
    assistant.run(AssistantRequest("and min?", (uuid4(),), history=history))
    assert [m.type for m in llm.seen[0]] == ["system", "human", "ai", "human"]


def test_stream_emits_steps_and_final() -> None:
    assistant, _, search = _assistant(
        [tool_call("search_datasheets", query="VDD"), AIMessage(content="VDD 3.47 V [1].")]
    )
    p = make_passage()
    search.passages.append(p)
    events = list(assistant.stream(AssistantRequest("Max VDD?", (p.document_id,))))
    steps = [e.step for e in events if isinstance(e, StepEvent)]
    assert steps[0] == "Checking the question is in scope"
    assert "Reading the datasheets" in steps
    assert any(isinstance(e, TokenEvent) for e in events)
    final = events[-1]
    assert isinstance(final, FinalEvent)
    assert final.answer.kind is AnswerKind.CITED
    assert final.sources == (p,)


def test_request_validation() -> None:
    with pytest.raises(ValueError, match="1 to 2000"):
        AssistantRequest(" ", (uuid4(),))
    with pytest.raises(ValueError, match="at least one"):
        AssistantRequest("q", ())


def test_format_sources_marks_figures_and_empty() -> None:
    assert "No matching" in format_sources([], 1)
    from dataclasses import replace

    fig = replace(make_passage(), source=ContentSource.VISION_MODEL, section_path=())
    text = format_sources([fig], 3)
    assert text.startswith("[3] pages [5] | (no section) | approximate")


def test_llm_scope_classifier_uses_structured_output() -> None:
    llm = ScriptedChatModel(
        replies=[
            tool_call("ScopeVerdict", topic="out_of_scope", reason="asks for a poem"),
        ]
    )
    history = [ChatMessage("user", "hi"), ChatMessage("assistant", "hello")]
    decision = LlmScopeClassifier(llm).classify("Write a poem", history)
    assert decision.topic is Topic.OUT_OF_SCOPE
    assert decision.reason == "asks for a poem"
    assert [m.type for m in llm.seen[0]] == ["system", "human", "ai", "human"]


def test_kpis_and_app_tid_reach_callbacks() -> None:
    from langchain_core.callbacks import BaseCallbackHandler

    from procurement_app.shared import kpis
    from procurement_app.shared.telemetry import bind_app_tid
    from tests.fakes import RecordingTelemetry

    seen: list[str] = []

    def callbacks_for(tid: str) -> list[BaseCallbackHandler]:
        seen.append(tid)
        return []

    t = RecordingTelemetry()
    assistant, _, search = _assistant(
        [
            tool_call("search_datasheets", query="VDD"),
            tool_call("made_up_tool", call_id="c2"),
            AIMessage(content="VDD 3.47 V [1]."),
        ],
        telemetry=t,
        callbacks_for=callbacks_for,
    )
    p = make_passage()
    search.passages.append(p)
    tid = "4bf92f3577b34da6a3ce929d0e0e4736"
    with bind_app_tid(tid):
        assistant.run(AssistantRequest("Max VDD?", (p.document_id,)))
    assert seen == [tid]
    assert t.labels_of(kpis.QUESTIONS) == [{"outcome": "cited", "engine": "agent"}]
    assert t.labels_of(kpis.SCOPE) == [{"topic": "component_specs"}]
    assert t.labels_of(kpis.TOOL_CALLS) == [
        {"outcome": "success", "tool": "search_datasheets"},
        {"outcome": "rejected", "tool": "unknown"},
    ]
    assert t.labels_of(kpis.CITATION_GATE) == [{"result": "passed"}]


def test_gate_kpis_for_refused_and_replaced() -> None:
    from procurement_app.shared import kpis
    from tests.fakes import RecordingTelemetry

    t = RecordingTelemetry()
    refused, _, _ = _assistant([], topic=Topic.OUT_OF_SCOPE, telemetry=t)
    refused.run(AssistantRequest("poem", (uuid4(),)))
    replaced, _, _ = _assistant([AIMessage(content="VF is 0.5 V.")], telemetry=t)
    list(replaced.stream(AssistantRequest("VF?", (uuid4(),))))
    assert t.labels_of(kpis.CITATION_GATE) == [{"result": "refused"}, {"result": "replaced"}]
    outcomes = [lab["outcome"] for lab in t.labels_of(kpis.QUESTIONS)]
    assert outcomes == ["refused", "not_found"]
