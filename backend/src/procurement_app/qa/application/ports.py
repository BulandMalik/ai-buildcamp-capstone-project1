"""Q&A ports.

Driven (outbound), satisfied by other contexts' published use cases (wired in bootstrap):
    PassageSearch          <- library.SearchPassages
    DocumentCatalog        <- library.ListDocuments (phase 1)
    RegionQuestionAnswerer <- diagram.AskAboutRegion (phase 6)
Driven, satisfied by qa's own adapters: ChatModel, ScopeClassifier.
Driving (inbound): Assistant, implemented by the LangGraph adapter and called by HTTP.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from procurement_app.qa.domain.models import Answer, ChatMessage
from procurement_app.qa.domain.scope import ScopeDecision
from procurement_app.shared.kernel import BBox, Passage


class PassageSearch(Protocol):
    def search(self, question: str, document_ids: Sequence[UUID], limit: int) -> list[Passage]: ...


class ChatModel(Protocol):
    def stream(self, messages: Sequence[ChatMessage]) -> Iterator[str]: ...


class ScopeClassifier(Protocol):
    def classify(self, question: str, history: Sequence[ChatMessage]) -> ScopeDecision: ...


@dataclass(frozen=True, slots=True)
class LibraryEntry:
    document_id: UUID
    title: str
    revision: str | None
    page_count: int


class DocumentCatalog(Protocol):
    def list_ready(self, document_ids: Sequence[UUID]) -> list[LibraryEntry]: ...


class RegionQuestionAnswerer(Protocol):
    def answer(self, document_id: UUID, page: int, bbox: BBox, question: str) -> str: ...


# ---- Driving port: what the HTTP adapter calls ---------------------------------


# Diagram's MIN_REGION_AREA (contexts do not import each other; a contract test keeps them equal).
MIN_REGION_AREA = 0.0005


@dataclass(frozen=True, slots=True)
class SelectedRegion:
    document_id: UUID
    page: int
    bbox: BBox

    def __post_init__(self) -> None:
        if self.page < 1:
            raise ValueError("region page must be >= 1")
        if self.bbox.area < MIN_REGION_AREA:
            raise ValueError("selected region is too small")


@dataclass(frozen=True, slots=True)
class AssistantRequest:
    question: str
    document_ids: tuple[UUID, ...]
    history: tuple[ChatMessage, ...] = ()
    region: SelectedRegion | None = None  # set in diagram mode

    def __post_init__(self) -> None:
        if not 1 <= len(self.question.strip()) <= 2000:
            raise ValueError("question must be 1 to 2000 characters")
        if not self.document_ids:
            raise ValueError("select at least one document")
        if self.region is not None and self.region.document_id not in self.document_ids:
            raise ValueError("the selected region must belong to one of the selected documents")


@dataclass(frozen=True, slots=True)
class StepEvent:
    """Progress for the UI, e.g. "checking scope", "searching datasheets"."""

    step: str


@dataclass(frozen=True, slots=True)
class TokenEvent:
    text: str


@dataclass(frozen=True, slots=True)
class FinalEvent:
    """Authoritative answer. Replaces streamed tokens if the final gate changed them."""

    answer: Answer
    sources: tuple[Passage, ...]


AssistantEvent = StepEvent | TokenEvent | FinalEvent


class Assistant(Protocol):
    def run(self, request: AssistantRequest) -> FinalEvent: ...

    def stream(self, request: AssistantRequest) -> Iterator[AssistantEvent]: ...
