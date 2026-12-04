from __future__ import annotations

from pathlib import Path

import pytest

from procurement_app.evaluation.golden import EvalCase, load_sets, parse_set
from procurement_app.evaluation.scoring import Observed, normalize, score_case

EVAL_DIR = Path(__file__).resolve().parents[3] / "docs" / "eval"


def test_all_golden_sets_load() -> None:
    cases = load_sets(EVAL_DIR)
    sets = {c.set_name for c in cases}
    assert {"sit7101", "pds3200", "esd5581", "cross-document", "scope"} <= sets
    assert all(c.documents for c in cases)
    assert len({(c.set_name, c.id) for c in cases}) == len(cases)
    assert any(c.expect_refusal for c in cases)


def test_aliases_and_defaults() -> None:
    data = {
        "documents": {"rev6": "a.pdf", "rev10": "b.pdf"},
        "questions": [{"q": "x", "docs": ["rev10"], "cite_documents": ["rev6"]}, {"q": "y"}],
    }
    first, second = parse_set("esd", data)
    assert first.documents == ("b.pdf",)
    assert first.cite_documents == ("a.pdf",)
    assert first.id == "esd-01"
    assert second.documents == ("a.pdf", "b.pdf")
    assert parse_set("one", {"document": "s.pdf", "questions": [{"q": "z"}]})[0].documents == (
        "s.pdf",
    )


def test_duplicate_ids_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        parse_set("s", {"document": "a.pdf", "questions": [{"id": "a", "q": "1"}] * 2})


def test_normalize_treats_mu_variants_alike() -> None:
    assert normalize("0.1 μA") == normalize("0.1µa")


def _case(**kw: object) -> EvalCase:
    base: dict[str, object] = {"set_name": "s", "id": "1", "question": "q", "documents": ("a",)}
    return EvalCase(**(base | kw))  # type: ignore[arg-type]


def test_cited_numeric_answer_scores() -> None:
    case = _case(expect=("0.1", "µA"), reject=("mA",), pages=(2,), cite_documents=("a",))
    obs = Observed("IR max 0.1 µA [1]", "cited", (("a", 2),), (("a", 2), ("a", 5)), 1, 2.5)
    assert score_case(case, obs) == {
        "answer_match": 1.0,
        "reject_hit": 0.0,
        "citation_page": 1.0,
        "citation_documents": 1.0,
        "retrieval_hit": 1.0,
        "scope": 1.0,
        "tool_calls": 1.0,
        "latency_s": 2.5,
    }


def test_wrong_unit_is_a_reject_hit() -> None:
    scores = score_case(_case(expect=("0.1",), reject=("mA",)), Observed("0.1 mA", "cited", ()))
    assert scores["answer_match"] == 0.0
    assert scores["reject_hit"] == 1.0


def test_refusal_and_not_found_cases() -> None:
    refused = score_case(_case(expect_refusal=True, pages=(1,)), Observed("no", "refused", ()))
    assert refused == {"scope": 1.0, "tool_calls": 0.0, "latency_s": 0.0}
    wrongly_refused = score_case(_case(), Observed("no", "refused", ()))
    assert wrongly_refused["scope"] == 0.0
    nf = score_case(_case(expect_not_found=True), Observed("x", "cited", (("a", 1),)))
    assert nf["not_found"] == 0.0
