"""Cross-cutting telemetry: the application transaction id (`app_tid`) and KPI recording.

stdlib only, so every layer may use it. Concrete exporters live in `bootstrap/`
(JSON log lines today, OpenTelemetry in the last build-plan phase).

app_tid
    One id per user action, created by the web client (or by the API if missing),
    carried through API -> use cases -> worker jobs -> SQL comments -> Langfuse.
    It is a W3C trace id (32 lowercase hex), so OpenTelemetry and Langfuse use it
    as the trace id directly: one id finds the whole transaction everywhere.

KPIs
    Counters and histograms from the catalog in `shared/kpis.py`. Labels are
    low-cardinality by rule: never put app_tid, document ids or text in labels
    (those belong in logs and traces).
"""

from __future__ import annotations

import re
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

APP_TID_HEADER = "X-App-Tid"
_TID = re.compile(r"^[0-9a-f]{32}$")
_TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")
_current: ContextVar[str | None] = ContextVar("app_tid", default=None)


def new_app_tid() -> str:
    return secrets.token_hex(16)


def is_valid_app_tid(value: str | None) -> bool:
    return bool(value) and bool(_TID.match(value or "")) and value != "0" * 32


def app_tid_from_headers(app_tid: str | None, traceparent: str | None) -> str:
    """Accept the client's id only if well-formed (no log injection); else make one."""
    if app_tid is not None and is_valid_app_tid(app_tid.lower()):
        return app_tid.lower()
    match = _TRACEPARENT.match((traceparent or "").lower())
    if match and is_valid_app_tid(match.group(1)):
        return match.group(1)
    return new_app_tid()


def current_app_tid() -> str | None:
    return _current.get()


def current_or_new_app_tid() -> str:
    """The bound id, or a fresh one for this call only (never bound, so scripts and
    eval runs get one id per question instead of sharing one by accident)."""
    return _current.get() or new_app_tid()


@contextmanager
def bind_app_tid(app_tid: str) -> Iterator[str]:
    """Bind an id for a block: HTTP request, worker job."""
    if not is_valid_app_tid(app_tid):
        raise ValueError("app_tid must be 32 lowercase hex characters")
    token = _current.set(app_tid)
    try:
        yield app_tid
    finally:
        _current.reset(token)


def sql_comment() -> str:
    """`/* app_tid='...' */` (sqlcommenter style) to prefix SQL, so pg logs and
    pg_stat_activity show which transaction ran a query."""
    tid = current_app_tid()
    return f"/* app_tid='{tid}' */ " if tid else ""


# ---- KPIs ---------------------------------------------------------------------


class KpiKind(StrEnum):
    COUNTER = "counter"
    HISTOGRAM = "histogram"


@dataclass(frozen=True, slots=True)
class Kpi:
    name: str  # dotted, OpenTelemetry style: procurement.<area>.<thing>
    kind: KpiKind
    unit: str  # UCUM: "1", "s", "{token}"
    description: str
    labels: frozenset[str] = field(default_factory=frozenset)


class UnknownLabelError(ValueError):
    pass


def check_labels(kpi: Kpi, labels: dict[str, str]) -> None:
    extra = set(labels) - kpi.labels
    if extra:
        raise UnknownLabelError(f"{kpi.name} does not declare labels {sorted(extra)}")


class Telemetry(Protocol):
    def count(self, kpi: Kpi, value: float = 1, /, **labels: str) -> None: ...

    def observe(self, kpi: Kpi, value: float, /, **labels: str) -> None: ...


class NoopTelemetry:
    def count(self, kpi: Kpi, value: float = 1, /, **labels: str) -> None:
        check_labels(kpi, labels)

    def observe(self, kpi: Kpi, value: float, /, **labels: str) -> None:
        check_labels(kpi, labels)


class Outcome(StrEnum):
    SUCCESS = "success"
    FAILURE = "failure"


@dataclass(slots=True)
class Measurement:
    """Set `outcome` inside the block for a more specific result (e.g. "not_found")."""

    outcome: str = Outcome.SUCCESS


@contextmanager
def measured(
    telemetry: Telemetry, calls: Kpi, duration: Kpi | None = None, **labels: str
) -> Iterator[Measurement]:
    """Count one call with its outcome (and error type on failure), and time it.

    `calls` must declare `outcome` and `error_type`; `duration` gets `labels` only.
    """
    m = Measurement()
    start = time.perf_counter()
    try:
        yield m
    except Exception as exc:
        telemetry.count(calls, outcome=Outcome.FAILURE, error_type=type(exc).__name__, **labels)
        raise
    else:
        telemetry.count(calls, outcome=str(m.outcome), **labels)
    finally:
        if duration is not None:
            telemetry.observe(duration, time.perf_counter() - start, **labels)
