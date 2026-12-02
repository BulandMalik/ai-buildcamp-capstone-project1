from __future__ import annotations

from uuid import uuid4

import pytest

from procurement_app.diagram.domain.models import RegionAnswer, RegionQuestion
from procurement_app.shared.kernel import BBox

BOX = BBox(0.1, 0.1, 0.6, 0.5)


def test_valid_region_question() -> None:
    q = RegionQuestion(uuid4(), 1, BOX, "Which pin is CLK?")
    assert q.page == 1
    assert RegionAnswer("Pin 6", b"png", "CLK 6").region_text == "CLK 6"


@pytest.mark.parametrize(
    ("page", "bbox", "question"),
    [
        (0, BOX, "q"),
        (1, BBox(0.1, 0.1, 0.11, 0.11), "q"),  # accidental click
        (1, BOX, "   "),
        (1, BOX, "x" * 2001),
    ],
)
def test_invalid_region_questions(page: int, bbox: BBox, question: str) -> None:
    with pytest.raises(ValueError):
        RegionQuestion(uuid4(), page, bbox, question)
