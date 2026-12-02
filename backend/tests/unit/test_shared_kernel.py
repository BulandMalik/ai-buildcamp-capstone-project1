from __future__ import annotations

import pytest

from procurement_app.shared.kernel import BBox, InvalidBBoxError, Provenance


def test_bbox_accepts_normalized_box() -> None:
    assert BBox(0.1, 0.2, 0.5, 0.6).area == pytest.approx(0.16)


@pytest.mark.parametrize(
    "coords",
    [
        (-0.1, 0.0, 0.5, 0.5),  # outside [0, 1]
        (0.0, 0.0, 1.2, 0.5),
        (0.5, 0.0, 0.5, 0.5),  # zero width
        (0.0, 0.6, 0.5, 0.5),  # inverted y
    ],
)
def test_bbox_rejects_invalid_coordinates(coords: tuple[float, float, float, float]) -> None:
    with pytest.raises(InvalidBBoxError):
        BBox(*coords)


def test_provenance_pages_are_one_based() -> None:
    with pytest.raises(ValueError, match="page must be >= 1"):
        Provenance(page=0, bbox=BBox(0, 0, 1, 1))
