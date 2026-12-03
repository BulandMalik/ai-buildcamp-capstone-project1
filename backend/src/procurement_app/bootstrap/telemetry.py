"""Telemetry exporters and logging. Today: structured JSON lines on stdout.

Every log line carries `app_tid`. KPI records are log lines with `"event": "kpi"`, so
they can be counted now with any log tool and, in the final build-plan phase, are
exported by an OpenTelemetry `Telemetry` adapter instead (same catalog, same labels).
"""

from __future__ import annotations

# Standard library: JSON encoding, logging, stdout, timing, typing and UUIDs.
import json
import logging
import sys
import time
from typing import Any
from uuid import UUID

# LangChain base classes for the callback that counts model calls.
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult

# KPI catalog (the names, units and labels) and the shared telemetry types.
from procurement_app.shared import kpis
from procurement_app.shared.telemetry import Kpi, Outcome, Telemetry, check_labels, current_app_tid

# Logger name for KPI records. Log tools can filter on it to find only the metrics.
KPI_LOGGER = "procurement.kpi"


class JsonFormatter(logging.Formatter):
    """Formats each log record as one line of JSON, for log tools to parse."""

    def format(self, record: logging.LogRecord) -> str:
        """Build the dict for one record, then encode it as a single JSON line."""
        line: dict[str, Any] = {
            # Timestamp in ISO 8601 form, with the timezone offset.
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            # Stamped when the record was created (see configure_logging), so queued or
            # async handlers still log the right transaction.
            "app_tid": getattr(record, "app_tid", None) or current_app_tid(),
        }
        # KPI records pass their data in `extra={"fields": ...}`. Merge it into the line.
        line.update(getattr(record, "fields", {}))
        # Include the traceback as text when the record came from an exception.
        if record.exc_info:
            line["exc"] = self.formatException(record.exc_info)
        # default=str turns values JSON cannot encode (such as UUIDs) into strings.
        return json.dumps(line, default=str)


# The factory that Python uses to create every LogRecord. Saved so the wrapper below can call it.
_base_factory = logging.getLogRecordFactory()


def _stamping_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
    """Create a log record and attach the current app_tid to it at creation time.

    Stamping here, rather than when the line is formatted, keeps the id that was active
    when the log call happened, even if the record is handled later on another thread.
    """
    record = _base_factory(*args, **kwargs)
    record.app_tid = current_app_tid()
    return record


def configure_logging(level: str = "INFO") -> None:
    """Send all logging to stdout as JSON lines, at the given level.

    Replaces the root logger's handlers, so call it once at startup. Without this call,
    logs use Python's default format and are not stamped with app_tid.
    """
    # Every record created after this point gets an app_tid.
    logging.setLogRecordFactory(_stamping_factory)
    # Write to stdout, which container log drivers collect.
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    # Replace the existing handlers, so each line is printed once.
    root.handlers[:] = [handler]
    root.setLevel(level)


class JsonLogTelemetry:
    """`Telemetry` adapter that writes each KPI as one structured log line.

    Implements the `Telemetry` port from `shared/telemetry.py` by logging instead of
    exporting metrics. Use cases never see this class: `bootstrap/container.py` creates it.
    """

    def __init__(self, logger: logging.Logger | None = None) -> None:
        """`logger` defaults to the `procurement.kpi` logger. Tests can pass their own."""
        self._log = logger or logging.getLogger(KPI_LOGGER)

    def count(self, kpi: Kpi, value: float = 1, /, **labels: str) -> None:
        """Log one counter increment (`value` defaults to 1)."""
        self._emit(kpi, value, labels)

    def observe(self, kpi: Kpi, value: float, /, **labels: str) -> None:
        """Log one histogram sample, such as a duration in seconds."""
        self._emit(kpi, value, labels)

    def _emit(self, kpi: Kpi, value: float, labels: dict[str, str]) -> None:
        """Check the labels against the catalog, then write one KPI line at INFO level."""
        # Reject undeclared labels before anything is logged.
        check_labels(kpi, labels)
        fields: dict[str, Any] = {
            # Marks the line as a KPI, so log tools can filter on "event": "kpi".
            "event": "kpi",
            "kpi": kpi.name,
            "kind": kpi.kind.value,
            "unit": kpi.unit,
            "value": value,
            "labels": labels,
        }
        # Also written on the line itself, so a KPI can be joined with traces and logs by id.
        fields["app_tid"] = current_app_tid()  # KPI lines are joinable to traces too
        # The message is the KPI name. The structured data travels in `fields` (see JsonFormatter).
        self._log.info(kpi.name, extra={"fields": fields})


class ModelKpiCallback(BaseCallbackHandler):
    """LangChain callback that counts every model call: outcome, duration and tokens.

    LangChain calls these methods around each model request. The callback records:
    the call count (`MODEL_CALLS`) with outcome, the duration (`MODEL_DURATION`), and
    the input and output tokens (`MODEL_TOKENS`).
    """

    def __init__(self, telemetry: Telemetry, provider: str, role: str = "chat") -> None:
        """`provider` and `role` become the labels on every KPI this callback records."""
        self._t = telemetry
        self._labels = {"provider": provider, "role": role}
        # Start times of calls in progress, keyed by run_id. Each call has its own run_id,
        # so overlapping calls cannot mix up their timings.
        self._started: dict[UUID, float] = {}

    def on_chat_model_start(
        self, serialized: Any, messages: Any, *, run_id: UUID, **_: Any
    ) -> None:
        """Called when a model request starts: remember when it began."""
        self._started[run_id] = time.perf_counter()

    def _done(self, run_id: UUID, **outcome: str) -> None:
        """Shared end-of-call logic: count the call and record its duration."""
        # Remove the start time. None means the start was never seen, so no duration is logged.
        start = self._started.pop(run_id, None)
        # One count per call, labelled with the outcome (plus error_type on failure).
        self._t.count(kpis.MODEL_CALLS, **outcome, **self._labels)
        if start is not None:
            self._t.observe(kpis.MODEL_DURATION, time.perf_counter() - start, **self._labels)

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **_: Any) -> None:
        """Called when a model call succeeds: record success and count its tokens."""
        self._done(run_id, outcome=Outcome.SUCCESS)
        # Sum the token counts over every generation in the response.
        usage: dict[str, Any] = {}
        for gens in response.generations:
            for gen in gens:
                # Each generation's message carries `usage_metadata` when the provider reports it.
                meta = getattr(getattr(gen, "message", None), "usage_metadata", None) or {}
                for key in ("input_tokens", "output_tokens"):
                    usage[key] = usage.get(key, 0) + int(meta.get(key, 0))
        # One token counter per direction. Skip zero, so providers that report no usage add nothing.
        for key, direction in (("input_tokens", "input"), ("output_tokens", "output")):
            if usage.get(key):
                self._t.count(kpis.MODEL_TOKENS, usage[key], direction=direction, **self._labels)

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **_: Any) -> None:
        """Called when a model call fails: record the failure and the exception class name."""
        self._done(run_id, outcome=Outcome.FAILURE, error_type=type(error).__name__)
