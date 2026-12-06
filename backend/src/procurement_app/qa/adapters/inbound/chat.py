"""HTTP routes of the qa context: `POST /api/chat` as a Server-Sent Events stream.

Events (one JSON object per `data:` line):
    step   {"step": "Reading the datasheets"}          progress for the UI
    token  {"text": "..."}                             streamed answer text
    final  {"kind", "text", "citations", "sources"}    the authoritative answer
    error  {"message": "..."}                          readable failure; the stream then ends

Only calls the assistant port. Provider failures are logged with their traceback and become
an `error` event, so the client never sees a broken connection without a reason.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from procurement_app.qa.application.ports import (
    Assistant,
    AssistantEvent,
    AssistantRequest,
    FinalEvent,
    StepEvent,
    TokenEvent,
)
from procurement_app.qa.domain.models import ChatMessage
from procurement_app.shared.kernel import BBox, Passage

logger = logging.getLogger(__name__)

UNAVAILABLE_MESSAGE = (
    "The assistant could not answer right now. The model provider may be unavailable or "
    "rate limited; try again in a moment."
)
MAX_DOCUMENTS = 20
MAX_HISTORY = 20


class TurnIn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    document_ids: list[UUID] = Field(min_length=1, max_length=MAX_DOCUMENTS)
    history: list[TurnIn] = Field(default_factory=list, max_length=MAX_HISTORY)

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("question must not be blank")
        return value

    def to_request(self) -> AssistantRequest:
        return AssistantRequest(
            question=self.question,
            document_ids=tuple(self.document_ids),
            history=tuple(ChatMessage(t.role, t.content) for t in self.history),
        )


def _bbox(box: BBox) -> list[float]:
    return [box.x0, box.y0, box.x1, box.y1]


def _source(passage: Passage) -> dict[str, Any]:
    return {
        "document_id": str(passage.document_id),
        "pages": sorted({p.page for p in passage.provenance}),
        "source": passage.source.value,
        "section_path": list(passage.section_path),
    }


def final_payload(event: FinalEvent) -> dict[str, Any]:
    """The `final` event: citations resolve their `[n]` to a document, page, boxes and source."""
    answer = event.answer
    citations = []
    for c in answer.citations:
        source = event.sources[c.marker - 1].source.value
        citations.append(
            {
                "marker": c.marker,
                "document_id": str(c.document_id),
                "page": c.page,
                "bboxes": [_bbox(b) for b in c.bboxes],
                "source": source,
                "snippet": c.snippet,
            }
        )
    sources = [{"marker": i, **_source(p)} for i, p in enumerate(event.sources, start=1)]
    return {
        "kind": answer.kind.value,
        "text": answer.text,
        "citations": citations,
        "sources": sources,
    }


def encode(event: AssistantEvent) -> str:
    if isinstance(event, StepEvent):
        return _sse("step", {"step": event.step})
    if isinstance(event, TokenEvent):
        return _sse("token", {"text": event.text})
    return _sse("final", final_payload(event))


def _sse(name: str, data: dict[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _stream(assistant: Assistant, request: AssistantRequest) -> Iterator[str]:
    try:
        for event in assistant.stream(request):
            yield encode(event)
    except Exception:
        # Last-resort boundary: any provider or framework failure ends the stream with a
        # readable error. The traceback is logged (with app_tid) so nothing is hidden.
        logger.exception("assistant failed while answering")
        yield _sse("error", {"message": UNAVAILABLE_MESSAGE})


def chat_router(assistant: Assistant) -> APIRouter:
    router = APIRouter(tags=["chat"])

    @router.post("/chat")
    def chat(body: ChatIn) -> StreamingResponse:
        request = body.to_request()
        return StreamingResponse(
            _stream(assistant, request),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return router
