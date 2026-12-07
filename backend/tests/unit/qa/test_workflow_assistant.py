"""The workflow engine (`PROCUREMENT_QA_ENGINE=workflow`): same rules, fixed pipeline."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from uuid import UUID, uuid4

import pytest

from procurement_app.diagram.application.ports import VisionModelError
from procurement_app.qa.application.ports import (
    Assistant,
    AssistantRequest,
    FinalEvent,
    LibraryEntry,
    SelectedRegion,
    StepEvent,
    TokenEvent,
)
from procurement_app.qa.application.workflow import WorkflowAssistant
from procurement_app.qa.domain.models import AnswerKind, ChatMessage
from procurement_app.qa.domain.scope import NOT_FOUND_MESSAGE, REFUSAL_MESSAGE, Topic
from procurement_app.shared import kpis
from procurement_app.shared.kernel import BBox, ContentSource, PageOutOfRangeError
from tests.conftest import make_passage
from tests.fakes import (
    FakeDocumentCatalog,
    FakePassageSearch,
    FakeRegionAnswerer,
    FakeScopeClassifier,
    RecordingTelemetry,
)


@dataclass
class SpyModel:
    replies: list[str]
    seen: list[list[ChatMessage]] = field(default_factory=list)

    def stream(self, messages: Sequence[ChatMessage]) -> Iterator[str]:
        self.seen.append(list(messages))
        yield from self.replies


def _setup(
    reply: str,
    topic: Topic = Topic.COMPONENT_SPECS,
    telemetry: RecordingTelemetry | None = None,
    regions: FakeRegionAnswerer | None = None,
) -> tuple[WorkflowAssistant, SpyModel, UUID]:
    doc = uuid4()
    passage = replace(make_passage("VDD max 3.47 V", page=5), document_id=doc)
    model = SpyModel(replies=re.findall(r"\S+\s*", reply))
    assistant = WorkflowAssistant(
        model=model,
        scope=FakeScopeClassifier(topic=topic),
        passages=FakePassageSearch(passages=[passage]),
        catalog=FakeDocumentCatalog(entries=[LibraryEntry(doc, "SiT7101", "Rev. 1.0", 16)]),
        regions=regions,
        telemetry=telemetry,
    )
    return assistant, model, doc


def test_satisfies_the_assistant_port() -> None:
    assistant, _, _ = _setup("x")
    port: Assistant = assistant  # static check: the workflow engine is an Assistant
    assert port is assistant


def test_retrieves_once_then_answers_with_a_cited_value() -> None:
    assistant, model, doc = _setup("VDD max is 3.47 V [1].")
    final = assistant.run(AssistantRequest("Max VDD?", (doc,)))

    assert final.answer.kind is AnswerKind.CITED
    assert [(c.marker, c.document_id, c.page) for c in final.answer.citations] == [(1, doc, 5)]
    assert [s.text for s in final.sources] == ["VDD max 3.47 V"]
    user = model.seen[0][-1]
    assert user.role == "user"
    assert "Selected documents:\n- SiT7101" in user.content
    assert "[1] pages [5]" in user.content
    assert user.content.endswith("Question: Max VDD?")


def test_a_single_model_call_and_the_system_prompt_has_no_tool_calls() -> None:
    assistant, model, doc = _setup("VDD 3.47 V [1].")
    assistant.run(AssistantRequest("Max VDD?", (doc,)))
    assert len(model.seen) == 1
    system = model.seen[0][0]
    assert system.role == "system" and "search_datasheets" not in system.content


def test_out_of_scope_is_refused_before_any_retrieval_or_model_call() -> None:
    telemetry = RecordingTelemetry()
    assistant, model, doc = _setup("never used", topic=Topic.OUT_OF_SCOPE, telemetry=telemetry)
    final = assistant.run(AssistantRequest("Write me a poem", (doc,)))

    assert final.answer.kind is AnswerKind.REFUSED
    assert final.answer.text == REFUSAL_MESSAGE
    assert final.sources == ()
    assert model.seen == []
    assert telemetry.labels_of(kpis.QUESTIONS) == [{"engine": "workflow", "outcome": "refused"}]
    assert telemetry.labels_of(kpis.CITATION_GATE) == [{"result": "refused"}]


def test_a_spec_value_without_a_citation_becomes_not_found() -> None:
    assistant, _, doc = _setup("The VDD limit is 9 V.")
    final = assistant.run(AssistantRequest("Max VDD?", (doc,)))
    assert final.answer.kind is AnswerKind.NOT_FOUND
    assert final.answer.text == NOT_FOUND_MESSAGE


def test_an_invalid_marker_is_removed_and_the_value_is_not_cited() -> None:
    assistant, _, doc = _setup("VDD max is 3.47 V [7].")
    final = assistant.run(AssistantRequest("Max VDD?", (doc,)))
    assert final.answer.kind is AnswerKind.NOT_FOUND


def test_the_model_saying_not_found_is_kept_and_counted_as_passed() -> None:
    telemetry = RecordingTelemetry()
    assistant, _, doc = _setup(NOT_FOUND_MESSAGE, telemetry=telemetry)
    final = assistant.run(AssistantRequest("Max VDD?", (doc,)))
    assert final.answer.kind is AnswerKind.NOT_FOUND
    assert telemetry.labels_of(kpis.CITATION_GATE) == [{"result": "passed"}]


def test_a_library_question_may_be_answered_from_the_selected_list() -> None:
    assistant, _, doc = _setup("You selected SiT7101, Rev. 1.0, 16 pages.", topic=Topic.LIBRARY)
    final = assistant.run(AssistantRequest("Which documents do I have?", (doc,)))
    assert final.answer.kind is AnswerKind.LIBRARY


def test_stream_emits_steps_tokens_then_one_final_event() -> None:
    assistant, _, doc = _setup("VDD max is 3.47 V [1].")
    events = list(assistant.stream(AssistantRequest("Max VDD?", (doc,))))

    steps = [e.step for e in events if isinstance(e, StepEvent)]
    assert steps == [
        "Checking the question is in scope",
        "Reading the datasheets",
        "Thinking",
        "Checking citations",
    ]
    tokens = "".join(e.text for e in events if isinstance(e, TokenEvent))
    assert tokens == "VDD max is 3.47 V [1]."
    assert isinstance(events[-1], FinalEvent)
    assert sum(isinstance(e, FinalEvent) for e in events) == 1


def test_history_is_sent_with_the_question_and_capped() -> None:
    assistant, model, doc = _setup("VDD 3.47 V [1].")
    history = tuple(ChatMessage("user", f"turn {i}") for i in range(10))
    assistant.run(AssistantRequest("And the min?", (doc,), history=history))
    contents = [m.content for m in model.seen[0]]
    # HISTORY_TURNS = 6: the last six of ten turns (4..9) reach the model, the older ones do not.
    assert "turn 3" not in contents and "turn 4" in contents and "turn 9" in contents


def test_gate_and_answer_kpis_are_recorded_for_a_cited_answer() -> None:
    telemetry = RecordingTelemetry()
    assistant, _, doc = _setup("VDD max is 3.47 V [1].", telemetry=telemetry)
    assistant.run(AssistantRequest("Max VDD?", (doc,)))
    assert telemetry.labels_of(kpis.QUESTIONS) == [{"engine": "workflow", "outcome": "cited"}]
    assert telemetry.labels_of(kpis.SCOPE) == [{"topic": "component_specs"}]
    assert telemetry.labels_of(kpis.CITATION_GATE) == [{"result": "passed"}]


def test_a_model_failure_propagates_to_the_caller() -> None:
    @dataclass
    class BrokenModel:
        def stream(self, messages: Sequence[ChatMessage]) -> Iterator[str]:
            raise ConnectionError("provider down")
            yield  # pragma: no cover - makes this a generator

    doc = uuid4()
    assistant = WorkflowAssistant(
        model=BrokenModel(),
        scope=FakeScopeClassifier(),
        passages=FakePassageSearch(passages=[replace(make_passage(), document_id=doc)]),
        catalog=FakeDocumentCatalog(),
    )
    with pytest.raises(ConnectionError):
        assistant.run(AssistantRequest("Max VDD?", (doc,)))


def test_a_source_marked_as_read_from_a_figure_is_labelled_approximate() -> None:
    doc = uuid4()
    figure = replace(
        make_passage("Curve crosses 1 A near 0.55 V", page=9),
        document_id=doc,
        source=ContentSource.VISION_MODEL,
    )
    model = SpyModel(replies=["About 0.55 V [1]."])
    assistant = WorkflowAssistant(
        model=model,
        scope=FakeScopeClassifier(),
        passages=FakePassageSearch(passages=[figure]),
        catalog=FakeDocumentCatalog(),
    )
    final = assistant.run(AssistantRequest("Voltage at 1 A?", (doc,)))
    assert "approximate (read from a figure)" in model.seen[0][-1].content
    assert final.answer.citations[0].marker == 1


def _region_setup(
    answerer: FakeRegionAnswerer,
) -> tuple[WorkflowAssistant, SpyModel, UUID, SelectedRegion]:
    assistant, model, doc = _setup("About 0.55 V at 1 A [1] (approximate).", regions=answerer)
    return assistant, model, doc, SelectedRegion(doc, 3, BBox(0.1, 0.1, 0.5, 0.5))


def test_a_selected_region_is_asked_and_becomes_source_one() -> None:
    answerer = FakeRegionAnswerer()
    assistant, model, doc, region = _region_setup(answerer)
    final = assistant.run(AssistantRequest("VF at 1 A?", (doc,), region=region))
    assert answerer.asked == ["VF at 1 A?"]
    assert final.sources[0].source is ContentSource.VISION_MODEL
    assert final.sources[0].provenance[0].page == 3
    assert final.answer.citations[0].page == 3
    assert "approximate" in model.seen[0][-1].content


def test_an_unreadable_region_falls_back_to_search_results() -> None:
    answerer = FakeRegionAnswerer(error=PageOutOfRangeError("page 3 is outside 1..2"))
    assistant, _, doc, region = _region_setup(answerer)
    final = assistant.run(AssistantRequest("VF at 1 A?", (doc,), region=region))
    assert [s.source for s in final.sources] == [ContentSource.TEXT_LAYER]


def test_a_vision_failure_surfaces_from_the_workflow() -> None:
    answerer = FakeRegionAnswerer(error=VisionModelError("vision request failed (HTTP 429)"))
    assistant, _, doc, region = _region_setup(answerer)
    with pytest.raises(VisionModelError):
        assistant.run(AssistantRequest("VF at 1 A?", (doc,), region=region))
