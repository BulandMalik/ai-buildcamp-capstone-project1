"""Worker loop of the Library context: poll for ingestion jobs until told to stop."""

from __future__ import annotations

import logging
import threading
from typing import Protocol

logger = logging.getLogger(__name__)


class RunsOneJob(Protocol):
    def run_once(self) -> bool:
        """Process one job; False when there was none."""
        ...


def run_worker(process: RunsOneJob, stop: threading.Event, poll_s: float) -> None:
    """Run jobs back to back; wait `poll_s` seconds when the queue is empty or a pass failed.

    Returns when `stop` is set (SIGTERM/SIGINT handlers in `bootstrap/worker.py` set it),
    after the job in progress has finished.
    """
    while not stop.is_set():
        try:
            worked = process.run_once()
        except Exception:
            # e.g. the database is restarting: keep the process alive and try again.
            logger.exception("worker pass failed")
            worked = False
        if not worked:
            stop.wait(poll_s)
