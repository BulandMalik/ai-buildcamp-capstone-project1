"""Worker entry point: `python -m procurement_app.bootstrap.worker`.

Applies pending migrations, then polls the `jobs` table until SIGTERM/SIGINT. The job in
progress finishes first, so `docker compose stop` does not cut an ingestion in half.
"""

from __future__ import annotations

import argparse
import logging
import signal
import threading
from collections.abc import Sequence
from types import FrameType

from procurement_app.bootstrap.container import build_container
from procurement_app.bootstrap.migrations import migrate_database
from procurement_app.bootstrap.telemetry import configure_logging
from procurement_app.library.adapters.inbound.worker import run_worker

logger = logging.getLogger(__name__)


def main(argv: Sequence[str] | None = None) -> int:
    argparse.ArgumentParser(
        prog="python -m procurement_app.bootstrap.worker",
        description="Process document ingestion jobs from Postgres until stopped.",
    ).parse_args(argv)

    container = build_container()
    settings = container.settings
    configure_logging(settings.log_level)

    stop = threading.Event()

    def request_stop(signum: int, _frame: FrameType | None) -> None:
        logger.info("received signal %d: stopping after the current job", signum)
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    migrate_database(str(settings.database_url), settings.migrations_dir)
    pool = container.library.pool
    pool.open(wait=True, timeout=30)
    logger.info("worker started")
    try:
        container.library.check_embedding_model.execute()  # logs an ERROR on a model mismatch
        run_worker(container.library.process_next_job, stop, settings.worker_poll_interval_s)
    finally:
        pool.close()
        logger.info("worker stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
