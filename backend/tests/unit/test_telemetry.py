from __future__ import annotations

import json
import logging
from uuid import uuid4

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from procurement_app.bootstrap.http import create_http_app
from procurement_app.bootstrap.telemetry import (
    JsonFormatter,
    JsonLogTelemetry,
    ModelKpiCallback,
    configure_logging,
)
from procurement_app.shared import kpis
from procurement_app.shared.telemetry import (
    APP_TID_HEADER,
    NoopTelemetry,
    UnknownLabelError,
    app_tid_from_headers,
    bind_app_tid,
    current_app_tid,
    current_or_new_app_tid,
    is_valid_app_tid,
    measured,
    new_app_tid,
    sql_comment,
)
from tests.fakes import RecordingTelemetry

TID = "4bf92f3577b34da6a3ce929d0e0e4736"


def test_app_tid_format_and_validation() -> None:
    tid = new_app_tid()
    assert is_valid_app_tid(tid)
    assert not is_valid_app_tid("0" * 32)
    assert not is_valid_app_tid(None)
    assert not is_valid_app_tid("x" * 32)


@pytest.mark.parametrize(
    ("header", "traceparent", "expected"),
    [
        (TID, None, TID),
        (TID.upper(), None, TID),
        (None, f"00-{TID}-00f067aa0ba902b7-01", TID),
        ("bad\nvalue", f"00-{TID}-00f067aa0ba902b7-01", TID),
    ],
)
def test_app_tid_from_headers(header: str | None, traceparent: str | None, expected: str) -> None:
    assert app_tid_from_headers(header, traceparent) == expected


def test_bad_headers_get_a_new_id() -> None:
    tid = app_tid_from_headers("'; drop table x; --", "garbage")
    assert is_valid_app_tid(tid)
    assert tid != TID


def test_bind_and_sql_comment() -> None:
    assert current_app_tid() is None
    assert sql_comment() == ""
    with bind_app_tid(TID):
        assert current_app_tid() == TID
        assert sql_comment() == f"/* app_tid='{TID}' */ "
    assert current_app_tid() is None
    with pytest.raises(ValueError, match="32 lowercase hex"), bind_app_tid("nope"):
        pass  # pragma: no cover


def test_current_or_new_app_tid_never_binds() -> None:
    with bind_app_tid(TID):
        assert current_or_new_app_tid() == TID
    first, second = current_or_new_app_tid(), current_or_new_app_tid()
    assert first != second
    assert current_app_tid() is None


def test_measured_records_success_failure_and_custom_outcome() -> None:
    t = RecordingTelemetry()
    with measured(t, kpis.SEARCHES, kpis.SEARCH_DURATION) as m:
        m.outcome = "empty"
    with pytest.raises(KeyError), measured(t, kpis.TOOL_CALLS, tool="search_datasheets"):
        raise KeyError("x")
    assert t.labels_of(kpis.SEARCHES) == [{"outcome": "empty"}]
    assert t.labels_of(kpis.SEARCH_DURATION) == [{}]
    assert t.labels_of(kpis.TOOL_CALLS) == [
        {"outcome": "failure", "error_type": "KeyError", "tool": "search_datasheets"}
    ]


def test_undeclared_labels_are_rejected() -> None:
    for t in (NoopTelemetry(), RecordingTelemetry(), JsonLogTelemetry()):
        with pytest.raises(UnknownLabelError):
            t.count(kpis.SEARCHES, document_id="123")
        with pytest.raises(UnknownLabelError):
            t.observe(kpis.SEARCH_DURATION, 1.0, app_tid=TID)
    NoopTelemetry().count(kpis.SEARCHES, outcome="hit")
    NoopTelemetry().observe(kpis.SEARCH_DURATION, 0.1)


def test_catalog_names_are_unique_and_never_label_ids() -> None:
    names = [k.name for k in kpis.CATALOG]
    assert len(names) == len(set(names)) >= 20
    assert all(n.startswith("procurement.") for n in names)
    forbidden = {"app_tid", "document_id", "question", "user"}
    assert not any(k.labels & forbidden for k in kpis.CATALOG)
    calls = [k for k in kpis.CATALOG if "outcome" in k.labels]
    assert all("error_type" in k.labels for k in calls)


def test_json_log_lines_carry_app_tid_and_kpi_fields(caplog: pytest.LogCaptureFixture) -> None:
    formatter = JsonFormatter()
    with caplog.at_level(logging.INFO, logger="procurement.kpi"), bind_app_tid(TID):
        JsonLogTelemetry().count(kpis.QUESTIONS, engine="agent", outcome="cited")
        JsonLogTelemetry().observe(kpis.QUESTION_DURATION, 1.5, engine="agent")
    first, second = (json.loads(formatter.format(r)) for r in caplog.records)
    assert first["app_tid"] == TID
    assert first["event"] == "kpi"
    assert first["kpi"] == "procurement.assistant.questions"
    assert first["labels"] == {"engine": "agent", "outcome": "cited"}
    assert second["value"] == 1.5
    assert second["kind"] == "histogram"


def test_json_formatter_includes_exceptions() -> None:
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        import sys

        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", None, sys.exc_info())
    line = json.loads(JsonFormatter().format(record))
    assert line["msg"] == "failed"
    assert "RuntimeError: boom" in line["exc"]
    assert line["app_tid"] is None


def test_configure_logging_installs_json_handler() -> None:
    root = logging.getLogger()
    saved = root.handlers[:], root.level, logging.getLogRecordFactory()
    try:
        configure_logging("WARNING")
        assert isinstance(root.handlers[0].formatter, JsonFormatter)
        assert root.level == logging.WARNING
        with bind_app_tid(TID):
            record = logging.getLogger("x").makeRecord("x", logging.INFO, "f", 1, "m", (), None)
        assert json.loads(JsonFormatter().format(record))["app_tid"] == TID
    finally:
        root.handlers[:] = saved[0]
        root.setLevel(saved[1])
        logging.setLogRecordFactory(saved[2])


def _app(t: RecordingTelemetry) -> TestClient:
    router = APIRouter()

    @router.get("/items/{item_id}")
    def item(item_id: str) -> dict[str, str | None]:
        return {"seen": current_app_tid()}

    @router.get("/boom")
    def boom() -> None:
        raise RuntimeError("x")

    app = create_http_app(cors_origins=[], routers=(router,), telemetry=t)
    return TestClient(app, base_url="http://localhost", raise_server_exceptions=False)


def test_middleware_propagates_and_returns_app_tid() -> None:
    t = RecordingTelemetry()
    client = _app(t)
    resp = client.get(f"/api/items/{uuid4()}", headers={APP_TID_HEADER: TID})
    assert resp.json() == {"seen": TID}
    assert resp.headers[APP_TID_HEADER] == TID
    assert t.labels_of(kpis.HTTP_REQUESTS) == [
        {"status_class": "2xx", "route": "/items/{item_id}", "method": "GET"}
    ]
    assert t.labels_of(kpis.HTTP_DURATION) == [{"route": "/items/{item_id}", "method": "GET"}]


def test_middleware_generates_id_and_counts_errors() -> None:
    t = RecordingTelemetry()
    client = _app(t)
    resp = client.get("/api/nope")
    assert is_valid_app_tid(resp.headers[APP_TID_HEADER])
    assert t.labels_of(kpis.HTTP_REQUESTS)[0]["route"] == "unmatched"
    assert client.get("/api/boom").status_code == 500
    assert t.labels_of(kpis.HTTP_REQUESTS)[1]["status_class"] == "5xx"


def test_model_kpi_callback_counts_calls_tokens_and_errors() -> None:
    t = RecordingTelemetry()
    cb = ModelKpiCallback(t, provider="azure_openai")
    run = uuid4()
    cb.on_chat_model_start({}, [], run_id=run)
    msg = AIMessage(
        content="x", usage_metadata={"input_tokens": 120, "output_tokens": 30, "total_tokens": 150}
    )
    cb.on_llm_end(LLMResult(generations=[[ChatGeneration(message=msg)]]), run_id=run)
    cb.on_llm_error(TimeoutError(), run_id=uuid4())
    calls = t.labels_of(kpis.MODEL_CALLS)
    assert calls[0] == {"outcome": "success", "provider": "azure_openai", "role": "chat"}
    assert calls[1]["outcome"] == "failure"
    assert calls[1]["error_type"] == "TimeoutError"
    tokens = [(v, lab["direction"]) for n, v, lab in t.records if n == kpis.MODEL_TOKENS.name]
    assert tokens == [(120, "input"), (30, "output")]
    assert len(t.labels_of(kpis.MODEL_DURATION)) == 1
