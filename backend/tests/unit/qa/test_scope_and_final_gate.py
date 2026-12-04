from __future__ import annotations

import pytest

from procurement_app.qa.domain.models import (
    AnswerKind,
    contains_spec_value,
    finalize_answer,
    refuse,
)
from procurement_app.qa.domain.scope import (
    GENERAL_PREFIX,
    NOT_FOUND_MESSAGE,
    REFUSAL_MESSAGE,
    ScopeDecision,
    Topic,
)
from tests.conftest import make_passage


def test_scope_decision_in_scope_and_needs_reason() -> None:
    assert ScopeDecision(Topic.COMPONENT_SPECS, "asks for VDD").in_scope
    assert not ScopeDecision(Topic.OUT_OF_SCOPE, "poem").in_scope
    with pytest.raises(ValueError, match="reason"):
        ScopeDecision(Topic.LIBRARY, " ")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("VDD max is 3.47 V", True),
        ("leakage 0.1µA", True),
        ("RDYN 0.22 Ω", True),
        ("-40 °C to 85 °C", True),
        ("8/20 µs", True),
        ("stability 50 ppb", True),
        ("A TVS diode clamps transient voltage spikes.", False),
        ("It has 16 pages and 4 Applications.", False),
        ("Use MSL 1 parts.", False),
    ],
)
def test_contains_spec_value(text: str, expected: bool) -> None:
    assert contains_spec_value(text) is expected


def test_cited_answer_passes() -> None:
    answer = finalize_answer("VDD max 3.47 V [1].", (make_passage(),), Topic.COMPONENT_SPECS)
    assert answer.kind is AnswerKind.CITED
    assert [c.page for c in answer.citations] == [5]


def test_uncited_spec_value_becomes_not_found() -> None:
    answer = finalize_answer("VDD max is 3.6 V.", (make_passage(),), Topic.COMPONENT_SPECS)
    assert answer.kind is AnswerKind.NOT_FOUND
    assert answer.text == NOT_FOUND_MESSAGE


def test_labelled_general_knowledge_without_values_passes() -> None:
    text = f"{GENERAL_PREFIX} A TVS diode diverts transient surges away from a line."
    answer = finalize_answer(text, (), Topic.DESIGN_APPLICATION)
    assert answer.kind is AnswerKind.GENERAL


def test_general_knowledge_with_values_is_blocked() -> None:
    text = f"{GENERAL_PREFIX} Typical TVS diodes clamp at 12 V."
    assert finalize_answer(text, (), Topic.DESIGN_APPLICATION).kind is AnswerKind.NOT_FOUND


def test_library_answers_need_no_citation() -> None:
    answer = finalize_answer("Selected: ESD5581 Rev 10.", (), Topic.LIBRARY)
    assert answer.kind is AnswerKind.LIBRARY
    assert finalize_answer("  ", (), Topic.LIBRARY).kind is AnswerKind.NOT_FOUND


def test_out_of_scope_topic_is_refused() -> None:
    assert finalize_answer("Paris [1]", (make_passage(),), Topic.OUT_OF_SCOPE) == refuse()
    assert refuse().text == REFUSAL_MESSAGE
