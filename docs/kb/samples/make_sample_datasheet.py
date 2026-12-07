"""Write a synthetic one-page "datasheet" PDF for local testing of the KB run loop.

Everything in it is invented (part EXAMPLE-OSC100, fictitious values). It reuses the
project's own test PDF builder, so run it from `backend/` with the tests on the path:

    cd backend
    PYTHONPATH=. uv run python ../docs/kb/samples/make_sample_datasheet.py /tmp/example-osc100.pdf
"""

from __future__ import annotations

import sys
from pathlib import Path

from tests.pdfs import make_text_pdf  # backend/tests/pdfs.py (stdlib-only PDF writer)

WORDS = [
    ("EXAMPLE-OSC100 Oscillator Datasheet", 72, 740),
    ("Rev 1.0  Document EX-0001", 72, 720),
    ("Table 1. Electrical Characteristics", 72, 680),
    ("Parameter  Min  Typ  Max  Unit", 72, 660),
    ("Supply voltage VDD  3.13  3.30  3.47  V", 72, 640),
    ("Operating temperature  -40  -  85  C", 72, 620),
    ("Pinout: VDD 10  CLK 6  GND 5", 72, 560),
    ("Ordering information: EXAMPLE-OSC100-A33", 72, 200),
]


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: make_sample_datasheet.py <output.pdf>", file=sys.stderr)
        return 2
    out = Path(sys.argv[1])
    out.write_bytes(make_text_pdf(WORDS))
    print(f"wrote {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
