"""Scope policy: the assistant only handles semiconductor and electronic-hardware questions.

The rule is enforced in three places, so no single one has to be perfect:
1. a scope check before the agent runs (`ScopeDecision`, from the `ScopeClassifier` port);
2. the agent's system prompt (qa/application/prompts.py);
3. `finalize_answer()` (qa/domain/models.py), which refuses uncited datasheet values.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Topic(StrEnum):
    """What a question is about. Everything except OUT_OF_SCOPE may be answered."""

    COMPONENT_SPECS = "component_specs"  # ratings, characteristics, pinout, timing, curves
    PACKAGE_ORDERING = "package_ordering"  # package, marking, part numbers, reel, MSL
    COMPLIANCE_QUALITY = "compliance_quality"  # RoHS, REACH, AEC-Q, reliability, revisions
    DESIGN_APPLICATION = "design_application"  # using the part in a circuit or board
    PROCUREMENT = "procurement"  # alternates, lifecycle, EOL, second source
    LIBRARY = "library"  # questions about the uploaded documents themselves
    OUT_OF_SCOPE = "out_of_scope"


@dataclass(frozen=True, slots=True)
class ScopeDecision:
    topic: Topic
    reason: str

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("a scope decision needs a reason (shown in traces)")

    @property
    def in_scope(self) -> bool:
        return self.topic is not Topic.OUT_OF_SCOPE


REFUSAL_MESSAGE = (
    "I can only help with semiconductor and electronic-hardware questions, such as part "
    "specifications, packages, ordering codes, compliance and design use of the parts in "
    "your uploaded datasheets."
)
NOT_FOUND_MESSAGE = "I couldn't find this in the selected datasheets."
GENERAL_PREFIX = "General knowledge (not from your datasheets):"
