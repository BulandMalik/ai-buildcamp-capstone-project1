"""`make eval` runner: SSE parsing, fixtures, running cases over HTTP and the report table.

The API is an in-memory `httpx.MockTransport`; no server, database or model is needed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest

from procurement_app.evaluation import runner
from procurement_app.evaluation.golden import EvalCase, parse_set
from procurement_app.evaluation.runner import (
    Answered,
    Api,
    CaseResult,
    ensure_documents,
    observe,
    parse_sse,
    render_table,
    run_case,
    summarize,
)
from procurement_app.evaluation.scoring import Observed


def _sse(events: list[tuple[str, dict[str, Any]]]) -> str:
    return "".join(f"event: {n}\ndata: {json.dumps(d)}\n\n" for n, d in events)


def _case(**extra: Any) -> EvalCase:
    data: dict[str, Any] = {"q": "Max VDD?", "pages": [5], "expect": ["3.47 V"]}
    data.update(extra)
    return parse_set("sample", {"document": "sample.pdf", "questions": [data]}).pop()


def test_parse_sse_reads_events_with_multi_line_data_and_ignores_noise() -> None:
    body = (
        ": keep-alive comment\n"
        "event: step\n"
        'data: {"step": "Thinking"}\n'
        "\n"
        "event: final\n"
        'data: {"kind": "cited",\n'
        'data: "text": "3.47 V [1]."}\n'
        "\n"
        "event: error\n"  # no data line: dropped
        "\n"
    ).splitlines(keepends=True)
    events = list(parse_sse(body))
    assert events == [
        ("step", {"step": "Thinking"}),
        ("final", {"kind": "cited", "text": "3.47 V [1]."}),
    ]


def test_observe_maps_document_ids_back_to_fixture_names() -> None:
    rev6, rev10 = str(uuid4()), str(uuid4())
    answered = _answered(
        {
            "kind": "cited",
            "text": "A [1] B [2]",
            "citations": [{"document_id": rev6, "page": 4}, {"document_id": rev10, "page": 4}],
            "sources": [
                {"document_id": rev6, "pages": [4, 5]},
                {"document_id": rev10, "pages": [4]},
            ],
        },
        tool_rounds=2,
    )
    obs = observe(answered, {rev6: "esd5581-rev6.pdf", rev10: "esd5581-rev10.pdf"})
    assert obs.cited == (("esd5581-rev6.pdf", 4), ("esd5581-rev10.pdf", 4))
    assert obs.retrieved == (
        ("esd5581-rev6.pdf", 4),
        ("esd5581-rev6.pdf", 5),
        ("esd5581-rev10.pdf", 4),
    )
    assert obs.kind == "cited" and obs.tool_calls == 2


def _answered(final: dict[str, Any] | None, tool_rounds: int = 1) -> Answered:
    return Answered(final, None, tool_rounds, 0.5, "a" * 32)


def test_missing_fixtures_are_skipped_and_others_uploaded_then_waited_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "POLL_S", 0.0)
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "new.pdf").write_bytes(b"%PDF-1.4 test")
    ready_id = str(uuid4())
    new_id = str(uuid4())
    polls: dict[str, int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == "/api/documents":
            return httpx.Response(200, json=[_doc(ready_id, "old.pdf", "ready")])
        if request.method == "POST" and path == "/api/documents":
            assert b'filename="new.pdf"' in request.content
            return httpx.Response(202, json=_doc(new_id, "new.pdf", "queued"))
        if request.method == "GET" and path == f"/api/documents/{new_id}":
            polls[new_id] = polls.get(new_id, 0) + 1
            status = "parsing" if polls[new_id] < 2 else "ready"
            return httpx.Response(200, json=_doc(new_id, "new.pdf", status))
        raise AssertionError(f"unexpected {request.method} {path}")

    api = _api(handler)
    ids = ensure_documents(api, ["old.pdf", "new.pdf", "sit7101.pdf"], fixtures)
    assert ids == {"new.pdf": new_id, "old.pdf": ready_id, "sit7101.pdf": None}


def test_a_document_that_fails_to_index_is_reported_not_used(tmp_path: Path) -> None:
    doc_id = str(uuid4())
    failed = _doc(doc_id, "bad.pdf", "failed", error="scan")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/documents":
            return httpx.Response(200, json=[failed])
        return httpx.Response(200, json=failed)

    assert ensure_documents(_api(handler), ["bad.pdf"], tmp_path) == {"bad.pdf": None}


def _doc(doc_id: str, filename: str, status: str, error: str | None = None) -> dict[str, Any]:
    return {"id": doc_id, "filename": filename, "status": status, "error": error}


def _api(handler: Any) -> Api:
    return Api("http://test/api", httpx.Client(transport=httpx.MockTransport(handler)))


def test_a_question_is_asked_with_its_documents_and_an_app_tid_and_scored() -> None:
    doc = str(uuid4())
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        seen["tid"] = request.headers["X-App-Tid"]
        events: list[tuple[str, dict[str, Any]]] = [
            ("step", {"step": "Reading the datasheets"}),
            ("step", {"step": "Reading the datasheets"}),
            (
                "final",
                {
                    "kind": "cited",
                    "text": "VDD max is 3.47 V [1].",
                    "citations": [{"document_id": doc, "page": 5}],
                    "sources": [{"document_id": doc, "pages": [5]}],
                },
            ),
        ]
        return httpx.Response(200, text=_sse(events), headers={"content-type": "text/event-stream"})

    case = _case()
    result = run_case(_api(handler), case, {"sample.pdf": doc}, {doc: "sample.pdf"})

    assert result.status == "ok"
    assert seen["body"] == {"question": "Max VDD?", "document_ids": [doc]}
    assert len(seen["tid"]) == 32 and result.app_tid == seen["tid"]
    assert result.scores["answer_match"] == 1.0
    assert result.scores["citation_page"] == 1.0
    assert result.scores["tool_calls"] == 2.0


def test_an_error_event_is_an_error_result_not_a_score() -> None:
    doc = str(uuid4())

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=_sse([("error", {"message": "provider down"})]))

    result = run_case(_api(handler), _case(), {"sample.pdf": doc}, {doc: "sample.pdf"})
    assert result.status == "error" and result.message == "provider down"
    assert result.scores == {}


def test_a_case_without_its_fixture_is_skipped_without_a_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    result = run_case(_api(handler), _case(), {"sample.pdf": None}, {})
    assert result.status == "skipped" and "sample.pdf" in result.message


def test_a_transport_failure_is_an_error_result() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    doc = str(uuid4())
    result = run_case(_api(handler), _case(), {"sample.pdf": doc}, {doc: "sample.pdf"})
    assert result.status == "error" and "refused" in result.message


def _result(
    case: EvalCase, status: str = "ok", scores: dict[str, float] | None = None
) -> CaseResult:
    return CaseResult(case, status, scores or {}, Observed("a", "cited", ()), "a" * 32, "")


def test_summary_averages_only_the_cases_where_a_score_applies() -> None:
    a = _case(id="s-01")
    b = _case(id="s-02")
    refusal = parse_set(
        "sample",
        {
            "document": "sample.pdf",
            "questions": [{"id": "s-03", "q": "Poem?", "expect_refusal": True}],
        },
    ).pop()
    results = [
        _result(
            a,
            scores={
                "answer_match": 1.0,
                "citation_page": 1.0,
                "scope": 1.0,
                "tool_calls": 2,
                "latency_s": 1.0,
            },
        ),
        _result(
            b,
            scores={
                "answer_match": 0.0,
                "citation_page": 1.0,
                "scope": 1.0,
                "tool_calls": 4,
                "latency_s": 3.0,
            },
        ),
        _result(refusal, scores={"scope": 1.0, "tool_calls": 0, "latency_s": 0.5}),
        _result(_case(id="s-04"), status="error"),
        _result(_case(id="s-05"), status="skipped"),
    ]
    row = summarize(results)["sample"]
    assert row["questions"] == 5 and row["ok"] == 3 and row["errors"] == 1 and row["skipped"] == 1
    assert row["answer_match"] == pytest.approx(0.5)
    assert row["citation_page"] == 1.0
    assert row["scope"] == 1.0
    assert row["tool_calls"] == pytest.approx(2.0)


def test_the_table_shows_percentages_counts_and_failed_cases() -> None:
    results = [
        _result(
            _case(id="s-01"), scores={"answer_match": 1.0, "reject_hit": 0.0, "latency_s": 2.0}
        ),
        _result(_case(id="s-02"), status="error"),
    ]
    text = render_table(results)
    lines = text.splitlines()
    assert lines[0].startswith("set")
    row = next(line for line in lines if line.startswith("sample"))
    assert "1/2" in row and "100%" in row and "2.0s" in row
    assert "error    s-02: " in text
    assert "targets:" in text
