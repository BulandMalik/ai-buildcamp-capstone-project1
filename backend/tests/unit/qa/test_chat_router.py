"""`POST /api/chat`: the SSE contract the web client and `make eval` depend on."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from procurement_app.evaluation.runner import parse_sse
from procurement_app.qa.adapters.inbound.chat import chat_router
from procurement_app.qa.application.workflow import WorkflowAssistant
from procurement_app.qa.domain.models import ChatMessage
from procurement_app.shared.kernel import ContentSource
from tests.conftest import make_passage
from tests.fakes import FakeDocumentCatalog, FakePassageSearch, FakeScopeClassifier


@dataclass
class ScriptedModel:
    reply: str = "VDD max is 3.47 V [1]."
    seen: list[list[ChatMessage]] = field(default_factory=list)

    def stream(self, messages: Sequence[ChatMessage]) -> Iterator[str]:
        self.seen.append(list(messages))
        yield from re.findall(r"\S+\s*", self.reply)


class BrokenModel:
    def stream(self, messages: Sequence[ChatMessage]) -> Iterator[str]:
        raise ConnectionError("Authorization: Bearer sk-test should never reach the client")
        yield  # pragma: no cover


def _client(model: Any, passages: list[Any] | None = None) -> tuple[TestClient, UUID]:
    doc = uuid4()
    found = passages if passages is not None else [replace(make_passage(), document_id=doc)]
    assistant = WorkflowAssistant(
        model=model,
        scope=FakeScopeClassifier(),
        passages=FakePassageSearch(passages=found),
        catalog=FakeDocumentCatalog(),
    )
    app = FastAPI()
    app.include_router(chat_router(assistant), prefix="/api")
    return TestClient(app), doc


def _post(client: TestClient, body: dict[str, Any]) -> Any:
    return client.post("/api/chat", json=body)


def test_streams_steps_tokens_and_a_final_answer_with_resolved_citations() -> None:
    client, doc = _client(ScriptedModel())
    response = _post(client, {"question": "Max VDD?", "document_ids": [str(doc)]})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = list(parse_sse(response.iter_lines()))
    names = [name for name, _ in events]
    assert names[0] == "step" and names[-1] == "final"
    assert "token" in names and names.count("final") == 1
    final = events[-1][1]
    assert final["kind"] == "cited"
    assert final["text"] == "VDD max is 3.47 V [1]."
    assert final["citations"] == [
        {
            "marker": 1,
            "document_id": str(doc),
            "page": 5,
            "bboxes": [[0.1, 0.2, 0.9, 0.3]],
            "source": "text_layer",
            "snippet": "VDD max 3.47 V",
        }
    ]
    assert final["sources"] == [
        {
            "marker": 1,
            "document_id": str(doc),
            "pages": [5],
            "source": "text_layer",
            "section_path": ["DC Characteristics"],
        }
    ]


def test_the_source_tag_of_a_figure_reaches_the_citation() -> None:
    doc = uuid4()
    figure = replace(
        make_passage("Curve crosses 1 A near 0.55 V", page=9),
        document_id=doc,
        source=ContentSource.VISION_MODEL,
    )
    client, _ = _client(ScriptedModel(reply="About 0.55 V [1]."), passages=[figure])
    events = list(
        parse_sse(_post(client, {"question": "V at 1 A?", "document_ids": [str(doc)]}).iter_lines())
    )
    final = events[-1][1]
    assert final["citations"][0]["source"] == "vision_model"


def test_the_question_is_trimmed_and_history_is_passed_to_the_model() -> None:
    model = ScriptedModel()
    client, doc = _client(model)
    body = {
        "question": "  Max VDD?  ",
        "document_ids": [str(doc)],
        "history": [
            {"role": "user", "content": "Which part is it?"},
            {"role": "assistant", "content": "SiT7101 [1]."},
        ],
    }
    list(parse_sse(_post(client, body).iter_lines()))
    contents = [m.content for m in model.seen[0]]
    assert contents[1:3] == ["Which part is it?", "SiT7101 [1]."]
    assert contents[-1].endswith("Question: Max VDD?")


def test_invalid_requests_are_rejected_before_any_work() -> None:
    model = ScriptedModel()
    client, doc = _client(model)
    cases: list[dict[str, Any]] = [
        {"question": "", "document_ids": [str(doc)]},
        {"question": "   ", "document_ids": [str(doc)]},
        {"question": "x" * 2001, "document_ids": [str(doc)]},
        {"question": "Max VDD?", "document_ids": []},
        {"question": "Max VDD?", "document_ids": ["not-a-uuid"]},
        {
            "question": "Max VDD?",
            "document_ids": [str(doc)],
            "history": [{"role": "robot", "content": "x"}],
        },
    ]
    for body in cases:
        assert _post(client, body).status_code == 422, body
    assert model.seen == []


def test_a_provider_failure_ends_the_stream_with_a_readable_error() -> None:
    client, doc = _client(BrokenModel())
    response = _post(client, {"question": "Max VDD?", "document_ids": [str(doc)]})

    assert response.status_code == 200  # the failure is in the stream, not the status code
    events = list(parse_sse(response.iter_lines()))
    assert [name for name, _ in events][-1] == "error"
    message = events[-1][1]["message"]
    assert "could not answer right now" in message
    assert "sk-test" not in message and "Authorization" not in message
    assert all(name != "final" for name, _ in events)
