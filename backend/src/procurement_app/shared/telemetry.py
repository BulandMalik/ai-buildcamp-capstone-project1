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

# Header the web client sends (frontend/src/api.ts) and the API echoes back on the response.
APP_TID_HEADER = "X-App-Tid"

# A valid app_tid: exactly 32 lowercase hex characters (the shape of a W3C trace id).
_TID = re.compile(r"^[0-9a-f]{32}$")

# W3C `traceparent` header: version-traceid-parentid-flags. Group 1 captures the trace id.
# The parent span id and flags are only checked for shape; the sampled flag is ignored.
_TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")

# The app_tid of the current request or job.
#
# Why a ContextVar and not a plain global: the API serves many requests at once, and a
# global would be shared by all of them. A ContextVar holds a separate value for each
# thread and each async task, so concurrent requests never see each other's id.
#
# How it is used:
#   _current.get()           read the value in this context (None if nothing is bound)
#   token = _current.set(x)  store x; the token remembers the previous value
#   _current.reset(token)    restore the previous value (done in bind_app_tid's finally)
#
# Caveats: asyncio.to_thread copies the context into the worker thread, so the id is
# visible there. A plain threading.Thread does not, and reads None. Other processes
# (the worker) never see this value; they get the id from the jobs row.
_current: ContextVar[str | None] = ContextVar("app_tid", default=None)


def new_app_tid() -> str:
    """A new random id: 16 secure random bytes as 32 lowercase hex characters."""
    return secrets.token_hex(16)


def is_valid_app_tid(value: str | None) -> bool:
    """True for 32 lowercase hex characters that are not all zeros.

    All zeros is not a valid W3C trace id, so it is rejected too.
    """
    return bool(value) and bool(_TID.match(value or "")) and value != "0" * 32


def app_tid_from_headers(app_tid: str | None, traceparent: str | None) -> str:
    """Accept the client's id only if well-formed (no log injection); else make one.

    Order of preference: the `X-App-Tid` header, then the trace id inside `traceparent`,
    then a newly generated id. Client values are checked against a strict pattern, so a
    malicious header cannot inject text into logs or SQL comments.
    """
    if app_tid is not None and is_valid_app_tid(app_tid.lower()):
        return app_tid.lower()
    match = _TRACEPARENT.match((traceparent or "").lower())
    if match and is_valid_app_tid(match.group(1)):
        return match.group(1)
    return new_app_tid()


def current_app_tid() -> str | None:
    """The id bound to the current request or job, or None when nothing is bound."""
    return _current.get()


def current_or_new_app_tid() -> str:
    """The bound id, or a fresh one for this call only (never bound, so scripts and
    eval runs get one id per question instead of sharing one by accident)."""
    return _current.get() or new_app_tid()


@contextmanager
def bind_app_tid(app_tid: str) -> Iterator[str]:
    """Bind an id for a block: HTTP request, worker job.

    Inside the block, logs, SQL comments and model callbacks read it through
    `current_app_tid()`. The previous value is restored on exit, even if the block raises.
    Raises ValueError if the id is malformed.
    """
    if not is_valid_app_tid(app_tid):
        raise ValueError("app_tid must be 32 lowercase hex characters")
    token = _current.set(app_tid)
    try:
        yield app_tid
    finally:
        _current.reset(token)


def sql_comment() -> str:
    """`/* app_tid='...' */` (sqlcommenter style) to prefix SQL, so pg logs and
    pg_stat_activity show which transaction ran a query.

    Returns an empty string when no id is bound. The id is validated hex, so it is safe
    to put in a SQL comment.
    """
    tid = current_app_tid()
    return f"/* app_tid='{tid}' */ " if tid else ""


# ---- KPIs ---------------------------------------------------------------------


class KpiKind(StrEnum):
    """Metric type. A counter only goes up; a histogram records a distribution (durations)."""

    COUNTER = "counter"
    HISTOGRAM = "histogram"


@dataclass(frozen=True, slots=True)
class Kpi:
    """One entry of the KPI catalog (`shared/kpis.py`): what is measured and which labels
    it may carry. Frozen, so catalog entries cannot change at runtime."""

    name: str  # dotted, OpenTelemetry style: procurement.<area>.<thing>
    kind: KpiKind
    unit: str  # UCUM: "1", "s", "{token}"
    description: str
    labels: frozenset[str] = field(default_factory=frozenset)


class UnknownLabelError(ValueError):
    """A KPI was recorded with a label its catalog entry does not declare."""


def check_labels(kpi: Kpi, labels: dict[str, str]) -> None:
    """Reject labels the KPI does not declare. Keeps labels low-cardinality by construction
    (no app_tid, ids or text), so metric storage cannot blow up."""
    extra = set(labels) - kpi.labels
    if extra:
        raise UnknownLabelError(f"{kpi.name} does not declare labels {sorted(extra)}")


class Telemetry(Protocol):
    """Port for recording KPIs. Implementations live in `bootstrap/` (JSON log lines today,
    OpenTelemetry later), so switching exporters changes no other code.

    `count` adds to a counter; `observe` records one value in a histogram.

    The ... bodies mean "no implementation here". The class is only a description.
    """

    def count(self, kpi: Kpi, value: float = 1, /, **labels: str) -> None: ...

    def observe(self, kpi: Kpi, value: float, /, **labels: str) -> None: ...


class NoopTelemetry:
    """Records nothing but still validates labels, so tests and scripts catch label mistakes."""

    def count(self, kpi: Kpi, value: float = 1, /, **labels: str) -> None:
        check_labels(kpi, labels)

    def observe(self, kpi: Kpi, value: float, /, **labels: str) -> None:
        check_labels(kpi, labels)


class Outcome(StrEnum):
    """Standard values for the `outcome` label."""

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

    On success the outcome is `m.outcome` ("success" unless the block changed it). On an
    exception it counts a failure with the exception's class name, then re-raises. The
    duration is recorded either way. Example:

        with measured(telemetry, calls_kpi, duration_kpi, tool="search") as m:
            results = search(query)
            if not results:
                m.outcome = "not_found"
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
