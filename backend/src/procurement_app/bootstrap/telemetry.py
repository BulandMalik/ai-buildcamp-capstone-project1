"""Telemetry exporters and logging. Today: structured JSON lines on stdout.

Every log line carries `app_tid`. KPI records are log lines with `"event": "kpi"`, so
they can be counted now with any log tool and, in the final build-plan phase, are
exported by an OpenTelemetry `Telemetry` adapter instead (same catalog, same labels).
"""

from __future__ import annotations

import json
import logging
import sys
import time
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult

from procurement_app.shared import kpis
from procurement_app.shared.telemetry import Kpi, Outcome, Telemetry, check_labels, current_app_tid

KPI_LOGGER = "procurement.kpi"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            # Stamped when the record was created (see configure_logging), so queued or
            # async handlers still log the right transaction.
            "app_tid": getattr(record, "app_tid", None) or current_app_tid(),
        }
        line.update(getattr(record, "fields", {}))
        if record.exc_info:
            line["exc"] = self.formatException(record.exc_info)
        return json.dumps(line, default=str)


_base_factory = logging.getLogRecordFactory()


def _stamping_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
    record = _base_factory(*args, **kwargs)
    record.app_tid = current_app_tid()
    return record


def configure_logging(level: str = "INFO") -> None:
    logging.setLogRecordFactory(_stamping_factory)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)


class JsonLogTelemetry:
    """`Telemetry` adapter that writes each KPI as one structured log line."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._log = logger or logging.getLogger(KPI_LOGGER)

    def count(self, kpi: Kpi, value: float = 1, /, **labels: str) -> None:
        self._emit(kpi, value, labels)

    def observe(self, kpi: Kpi, value: float, /, **labels: str) -> None:
        self._emit(kpi, value, labels)

    def _emit(self, kpi: Kpi, value: float, labels: dict[str, str]) -> None:
        check_labels(kpi, labels)
        fields: dict[str, Any] = {
            "event": "kpi",
            "kpi": kpi.name,
            "kind": kpi.kind.value,
            "unit": kpi.unit,
            "value": value,
            "labels": labels,
        }
        fields["app_tid"] = current_app_tid()  # KPI lines are joinable to traces too
        self._log.info(kpi.name, extra={"fields": fields})


class ModelKpiCallback(BaseCallbackHandler):
    """Counts every LangChain model call: outcome, duration and tokens per direction."""

    def __init__(self, telemetry: Telemetry, provider: str, role: str = "chat") -> None:
        self._t = telemetry
        self._labels = {"provider": provider, "role": role}
        self._started: dict[UUID, float] = {}

    def on_chat_model_start(
        self, serialized: Any, messages: Any, *, run_id: UUID, **_: Any
    ) -> None:
        self._started[run_id] = time.perf_counter()

    def _done(self, run_id: UUID, **outcome: str) -> None:
        start = self._started.pop(run_id, None)
        self._t.count(kpis.MODEL_CALLS, **outcome, **self._labels)
        if start is not None:
            self._t.observe(kpis.MODEL_DURATION, time.perf_counter() - start, **self._labels)

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **_: Any) -> None:
        self._done(run_id, outcome=Outcome.SUCCESS)
        usage: dict[str, Any] = {}
        for gens in response.generations:
            for gen in gens:
                meta = getattr(getattr(gen, "message", None), "usage_metadata", None) or {}
                for key in ("input_tokens", "output_tokens"):
                    usage[key] = usage.get(key, 0) + int(meta.get(key, 0))
        for key, direction in (("input_tokens", "input"), ("output_tokens", "output")):
            if usage.get(key):
                self._t.count(kpis.MODEL_TOKENS, usage[key], direction=direction, **self._labels)

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **_: Any) -> None:
        self._done(run_id, outcome=Outcome.FAILURE, error_type=type(error).__name__)
