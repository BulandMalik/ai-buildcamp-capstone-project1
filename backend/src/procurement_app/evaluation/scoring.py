"""Deterministic scores for one answered eval case. Pure functions: tested without a stack.

Every score is 1.0 (pass), 0.0 (fail) or None (not applicable to this case). The same
functions run locally and as Langfuse evaluators, so both report the same numbers.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from procurement_app.evaluation.golden import EvalCase

Score = float | None


@dataclass(frozen=True, slots=True)
class Observed:
    """What the assistant returned for a case, flattened for scoring."""

    answer: str
    kind: str  # AnswerKind value: cited | general | library | not_found | refused
    cited: tuple[tuple[str, int], ...]  # (document filename, page) per citation
    retrieved: tuple[tuple[str, int], ...] = ()  # (document filename, page) per source
    tool_calls: int = 0
    latency_s: float = 0.0


def normalize(text: str) -> str:
    """Case-insensitive, spaces ignored, micro sign and Greek mu treated alike."""
    text = unicodedata.normalize("NFKC", text).replace("μ", "µ")
    return "".join(text.split()).casefold()


def normalize_exact(text: str) -> str:
    """Like `normalize` but case-sensitive: units differ by case (mA vs MA, ms vs Ms)."""
    text = unicodedata.normalize("NFKC", text).replace("\u03bc", "\u00b5")
    return "".join(text.split())


def _has_reject(case: EvalCase, answer: str) -> bool:
    got = normalize_exact(answer)
    return any(normalize_exact(r) in got for r in case.reject)


def answer_match(case: EvalCase, obs: Observed) -> Score:
    if not case.expect and not case.reject:
        return None
    got = normalize(obs.answer)
    has_all = all(normalize(e) in got for e in case.expect)
    return float(has_all and not _has_reject(case, obs.answer))


def reject_hit(case: EvalCase, obs: Observed) -> Score:
    """1.0 when a known-wrong string (e.g. "0.1 mA") appears. Target: always 0."""
    if not case.reject:
        return None
    return float(_has_reject(case, obs.answer))


def citation_page(case: EvalCase, obs: Observed) -> Score:
    if not case.pages or case.expect_not_found or case.expect_refusal:
        return None
    return float(any(page in case.pages for _, page in obs.cited))


def citation_documents(case: EvalCase, obs: Observed) -> Score:
    if not case.cite_documents:
        return None
    cited = {doc for doc, _ in obs.cited}
    return float(set(case.cite_documents) <= cited)


def retrieval_hit(case: EvalCase, obs: Observed) -> Score:
    if not case.pages or case.expect_not_found or case.expect_refusal:
        return None
    return float(any(page in case.pages for _, page in obs.retrieved))


def not_found(case: EvalCase, obs: Observed) -> Score:
    if not case.expect_not_found:
        return None
    return float(obs.kind == "not_found")


def scope(case: EvalCase, obs: Observed) -> Score:
    """Out-of-scope questions must be refused; in-scope ones must not be."""
    return float((obs.kind == "refused") == case.expect_refusal)


SCORERS = {
    "answer_match": answer_match,
    "reject_hit": reject_hit,
    "citation_page": citation_page,
    "citation_documents": citation_documents,
    "retrieval_hit": retrieval_hit,
    "not_found": not_found,
    "scope": scope,
}


def score_case(case: EvalCase, obs: Observed) -> dict[str, float]:
    """All applicable scores, plus cost signals that are always reported."""
    scores = {name: fn(case, obs) for name, fn in SCORERS.items()}
    out = {k: v for k, v in scores.items() if v is not None}
    out["tool_calls"] = float(obs.tool_calls)
    out["latency_s"] = obs.latency_s
    return out
