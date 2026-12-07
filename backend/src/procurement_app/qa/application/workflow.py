"""The fixed retrieve-then-answer engine (`PROCUREMENT_QA_ENGINE=workflow`).

No agent and no tools: scope check, one retrieval, one model call, then the same final gate
as the agent (`finalize_answer`). It is the baseline the agent is compared with in `make eval`.
Framework-free: it only talks to ports, so it is tested with fakes.
"""

from __future__ import annotations

from collections.abc import Iterator

from procurement_app.qa.application.ports import (
    AssistantEvent,
    AssistantRequest,
    ChatModel,
    DocumentCatalog,
    FinalEvent,
    PassageSearch,
    RegionQuestionAnswerer,
    ScopeClassifier,
    StepEvent,
    TokenEvent,
)
from procurement_app.qa.application.prompts import (
    WORKFLOW_SYSTEM_PROMPT,
    format_workflow_question,
)
from procurement_app.qa.application.regions import REGION_UNAVAILABLE, region_passage
from procurement_app.qa.domain.models import AnswerKind, ChatMessage, finalize_answer, refuse
from procurement_app.qa.domain.scope import NOT_FOUND_MESSAGE
from procurement_app.shared import kpis
from procurement_app.shared.kernel import Passage
from procurement_app.shared.telemetry import NoopTelemetry, Telemetry, measured

ENGINE = "workflow"
TOP_K = 8
HISTORY_TURNS = 6  # earlier turns the model sees, to resolve follow-up questions


class WorkflowAssistant:
    """Implements the `Assistant` port with a fixed pipeline."""

    def __init__(
        self,
        *,
        model: ChatModel,
        scope: ScopeClassifier,
        passages: PassageSearch,
        catalog: DocumentCatalog,
        regions: RegionQuestionAnswerer | None = None,
        telemetry: Telemetry | None = None,
        top_k: int = TOP_K,
    ) -> None:
        self._model = model
        self._scope = scope
        self._passages = passages
        self._catalog = catalog
        self._regions = regions
        self._t = telemetry or NoopTelemetry()
        self._top_k = top_k

    def run(self, request: AssistantRequest) -> FinalEvent:
        final: FinalEvent | None = None
        for event in self.stream(request):
            if isinstance(event, FinalEvent):
                final = event
        assert final is not None, "the workflow always ends with a final event"  # noqa: S101
        return final

    def stream(self, request: AssistantRequest) -> Iterator[AssistantEvent]:
        with measured(self._t, kpis.QUESTIONS, kpis.QUESTION_DURATION, engine=ENGINE) as m:
            yield StepEvent("Checking the question is in scope")
            decision = self._scope.classify(request.question, request.history)
            self._t.count(kpis.SCOPE, topic=decision.topic.value)
            if not decision.in_scope:
                self._t.count(kpis.CITATION_GATE, result="refused")
                m.outcome = "refused"
                yield FinalEvent(answer=refuse(), sources=())
                return

            yield StepEvent("Reading the datasheets")
            found = self._passages.search(request.question, request.document_ids, self._top_k)
            if (region_source := self._region_source(request)) is not None:
                found = [region_source, *found]  # the selected region is source [1]
            selected = [e.title for e in self._catalog.list_ready(request.document_ids)]
            messages = self._messages(request, selected, found)

            yield StepEvent("Thinking")
            parts: list[str] = []
            for token in self._model.stream(messages):
                parts.append(token)
                yield TokenEvent(token)

            yield StepEvent("Checking citations")
            text = "".join(parts).strip()
            answer = finalize_answer(text, tuple(found), decision.topic)
            # Same labels as the agent's citation gate: passed | replaced | refused.
            replaced = answer.kind is AnswerKind.NOT_FOUND and text != NOT_FOUND_MESSAGE
            if answer.kind is AnswerKind.REFUSED:
                result = "refused"
            else:
                result = "replaced" if replaced else "passed"
            self._t.count(kpis.CITATION_GATE, result=result)
            m.outcome = answer.kind.value
            yield FinalEvent(answer=answer, sources=tuple(found))

    def _region_source(self, request: AssistantRequest) -> Passage | None:
        """Diagram mode parity with the agent: ask the vision model about the selected region."""
        if request.region is None or self._regions is None:
            return None
        region = request.region
        try:
            text = self._regions.answer(
                region.document_id, region.page, region.bbox, request.question
            )
        except REGION_UNAVAILABLE:
            return None  # answer from search results only
        return region_passage(region, text)

    @staticmethod
    def _messages(
        request: AssistantRequest, selected: list[str], found: list[Passage]
    ) -> list[ChatMessage]:
        history = [ChatMessage(m.role, m.content) for m in request.history[-HISTORY_TURNS:]]
        return [
            ChatMessage("system", WORKFLOW_SYSTEM_PROMPT),
            *history,
            ChatMessage("user", format_workflow_question(request.question, selected, found)),
        ]
