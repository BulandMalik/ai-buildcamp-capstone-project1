"""Q&A domain: answers, citations and the rule that every claim is cited."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from procurement_app.qa.domain.scope import (
    GENERAL_PREFIX,
    NOT_FOUND_MESSAGE,
    REFUSAL_MESSAGE,
    Topic,
)
from procurement_app.shared.kernel import BBox, Passage


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: str  # "system" | "user" | "assistant"
    content: str


@dataclass(frozen=True, slots=True)
class Citation:
    """A validated `[n]` marker in an answer, resolved to its source location."""

    marker: int
    document_id: UUID
    page: int
    bboxes: tuple[BBox, ...]
    snippet: str


class AnswerKind(StrEnum):
    CITED = "cited"  # every datasheet fact carries a valid [n] marker
    GENERAL = "general"  # labelled general knowledge, no datasheet values
    LIBRARY = "library"  # about the uploaded documents (list, revisions)
    NOT_FOUND = "not_found"
    REFUSED = "refused"  # out of scope


@dataclass(frozen=True, slots=True)
class Answer:
    text: str
    citations: tuple[Citation, ...] = ()
    kind: AnswerKind = AnswerKind.CITED

    @property
    def is_grounded(self) -> bool:
        return bool(self.citations)


_MARKER = re.compile(r"\[(\d{1,3})\]")


def resolve_citations(text: str, sources: tuple[Passage, ...]) -> Answer:
    """Keep `[n]` markers that point at a real source (1-based); drop the rest.

    Each kept marker becomes one Citation at the first page of its passage.
    """
    kept: dict[int, Citation] = {}

    def check(match: re.Match[str]) -> str:
        n = int(match.group(1))
        if not 1 <= n <= len(sources):
            return ""
        if n not in kept:
            p = sources[n - 1]
            first = p.provenance[0].page if p.provenance else 1
            kept[n] = Citation(
                marker=n,
                document_id=p.document_id,
                page=first,
                bboxes=tuple(pr.bbox for pr in p.provenance if pr.page == first),
                snippet=p.text[:200],
            )
        return match.group(0)

    cleaned = _MARKER.sub(check, text)
    return Answer(text=cleaned, citations=tuple(kept[k] for k in sorted(kept)))


# A number followed by an electrical/physical unit, e.g. "3.3 V", "0.1µA", "-40 °C".
_SPEC_VALUE = re.compile(
    r"\d(?:[\d.,]*)\s*(?:[kMGmuµnp]?(?:V|A|W|Hz|F|H|s|Ω|ohms?)|°C|ppm|ppb|dB[mc]?|%)(?![A-Za-z])"
)


def contains_spec_value(text: str) -> bool:
    return bool(_SPEC_VALUE.search(text))


def refuse() -> Answer:
    return Answer(text=REFUSAL_MESSAGE, kind=AnswerKind.REFUSED)


def finalize_answer(text: str, sources: tuple[Passage, ...], topic: Topic) -> Answer:
    """The last gate before an answer reaches the user (runs after the agent).

    - Answers with at least one valid citation pass (invalid markers are dropped).
    - Questions about the library itself may be answered without citations.
    - Uncited answers must be labelled general knowledge and must not state spec values:
      a number with a unit that no source backs is the failure we care most about.
    - Everything else becomes the "not found" answer.
    """
    if topic is Topic.OUT_OF_SCOPE:
        return refuse()
    answer = resolve_citations(text, sources)
    if answer.citations:
        return answer
    if topic is Topic.LIBRARY and text.strip():
        return Answer(text=text.strip(), kind=AnswerKind.LIBRARY)
    stripped = text.strip()
    if stripped.startswith(GENERAL_PREFIX) and not contains_spec_value(stripped):
        return Answer(text=stripped, kind=AnswerKind.GENERAL)
    return Answer(text=NOT_FOUND_MESSAGE, kind=AnswerKind.NOT_FOUND)
