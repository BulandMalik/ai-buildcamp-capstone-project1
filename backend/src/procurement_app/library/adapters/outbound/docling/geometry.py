"""Docling boxes (PDF points) to the app's normalized boxes. The only place that converts.

Docling reports boxes in points with an origin at the bottom-left (`BOTTOMLEFT`, so the
top edge `t` is larger than the bottom edge `b`) or the top-left (`TOPLEFT`). The app uses
`[0, 1]` with a top-left origin (`shared.kernel.BBox`). Kept free of Docling imports: the
origin arrives as its name.
"""

from __future__ import annotations

import math

from procurement_app.shared.kernel import BBox

BOTTOM_LEFT = "BOTTOMLEFT"
TOP_LEFT = "TOPLEFT"


def to_bbox(
    left: float,
    top: float,
    right: float,
    bottom: float,
    origin: str,
    page_width: float,
    page_height: float,
) -> BBox | None:
    """Normalize a box to [0, 1] with a top-left origin, or None when it has no area.

    Coordinates slightly outside the page are clamped to its edge; a box that is entirely
    outside, degenerate (zero width or height) or not finite is dropped.
    """
    values = (left, top, right, bottom, page_width, page_height)
    if not all(math.isfinite(v) for v in values) or page_width <= 0 or page_height <= 0:
        return None
    if origin == BOTTOM_LEFT:
        top, bottom = page_height - top, page_height - bottom
    elif origin != TOP_LEFT:
        raise ValueError(f"unknown coordinate origin {origin!r}")
    x0, x1 = sorted((left / page_width, right / page_width))
    y0, y1 = sorted((top / page_height, bottom / page_height))
    x0, y0, x1, y1 = (min(1.0, max(0.0, c)) for c in (x0, y0, x1, y1))
    if x0 >= x1 or y0 >= y1:
        return None
    return BBox(x0, y0, x1, y1)
