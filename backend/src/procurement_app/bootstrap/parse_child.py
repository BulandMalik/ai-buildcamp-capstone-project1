"""Child process entry point: parse one PDF with Docling.

`python -m procurement_app.bootstrap.parse_child --pdf IN --out RESULT.json --progress P.json
--options JSON [--app-tid TID]`

Started by `IsolatedParser` (library/adapters/outbound/docling/isolated.py) once per
document, with a scrubbed environment and a time limit enforced from outside. Writes the
result and progress as JSON files; exit status 0 means the result file is complete. The API
process never imports this module or Docling.
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import resource
from collections.abc import Sequence
from pathlib import Path

from procurement_app.bootstrap.telemetry import configure_logging
from procurement_app.shared.telemetry import bind_app_tid

logger = logging.getLogger(__name__)


def _args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m procurement_app.bootstrap.parse_child")
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--progress", type=Path, required=True)
    parser.add_argument("--options", required=True, help="DoclingOptions as JSON")
    parser.add_argument("--app-tid", default=None)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _args(argv)
    configure_logging(os.environ.get("PROCUREMENT_LOG_LEVEL", "INFO"))
    with contextlib.suppress(ValueError, OSError):  # a crash must not leave a core dump of PDF text
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        with bind_app_tid(args.app_tid) if args.app_tid else contextlib.nullcontext():
            return _run(args)
    except Exception:
        logger.exception("parsing failed")
        return 1


def _run(args: argparse.Namespace) -> int:
    # Imported here so that the logging above is configured first and an import failure
    # (a broken install) is logged with the job's app_tid.
    from procurement_app.library.adapters.outbound.docling.codec import (
        encode_progress,
        encode_result,
        write_text_atomic,
    )
    from procurement_app.library.adapters.outbound.docling.converter import convert_pdf
    from procurement_app.library.adapters.outbound.docling.options import DoclingOptions

    options = DoclingOptions.from_json(args.options)
    if not args.pdf.is_file():
        logger.error("input PDF not found")
        return 2

    def report(done: int, total: int) -> None:
        write_text_atomic(args.progress, encode_progress(done, total))

    logger.info("parsing started (ocr=%s, engine=%s)", options.do_ocr, options.ocr_engine)
    parsed = convert_pdf(args.pdf, options, report)
    write_text_atomic(args.out, encode_result(parsed))
    logger.info("parsing finished: %d pages, %d elements", parsed.page_count, len(parsed.elements))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
