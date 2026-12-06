"""`make eval`: run the golden sets against a running API and report the scores.

    scripts/with-dev-env.sh uv run python -m procurement_app.evaluation.runner \
        [--api URL] [--set NAME]

1. uploads the fixture PDFs that the sets need and are missing (from backend/tests/fixtures)
   and waits until each one is `ready`;
2. asks every question over `POST /api/chat` (SSE), with its own app_tid so the trace can be found;
3. scores each answer with `evaluation/scoring.py` and prints a table per set;
4. with `PROCUREMENT_LANGFUSE_ENABLED=true`, syncs the sets to Langfuse datasets, records a
   Langfuse experiment, and attaches every score to the question's trace.

Progress goes through `logging`; the final table is the command's output.
"""

from __future__ import annotations

import argparse
import json
import logging
import secrets
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from procurement_app.bootstrap.settings import Settings
from procurement_app.evaluation.golden import EvalCase, load_sets
from procurement_app.evaluation.scoring import Observed, score_case

if TYPE_CHECKING:  # the Langfuse SDK is imported only when tracing is on
    from langfuse import Evaluation
    from langfuse.experiment import LocalExperimentItem

logger = logging.getLogger("procurement.eval")

DEFAULT_API = "http://localhost:8000/api"
REPO_ROOT = Path(__file__).resolve().parents[4]
SETS_DIR = REPO_ROOT / "docs" / "eval"
FIXTURES_DIR = REPO_ROOT / "backend" / "tests" / "fixtures"
READY_TIMEOUT_S = 1800.0
POLL_S = 3.0
TARGET_TEXT = "targets: 90% retrieval, 90% page, 80% answer match, 100% scope, 0 reject hits"

# The scores shown in the table, in order (scoring.SCORERS plus the cost signals).
COLUMNS = (
    "retrieval_hit",
    "citation_page",
    "answer_match",
    "not_found",
    "scope",
    "reject_hit",
    "tool_calls",
    "latency_s",
)


# ---- SSE and API client -------------------------------------------------------


def parse_sse(lines: Iterable[str]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield `(event, data)` for each Server-Sent Event in `lines`."""
    event: str | None = None
    data: list[str] = []
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line:
            if event is not None and data:
                yield event, json.loads("\n".join(data))
            event, data = None, []
        elif line.startswith("event:"):
            event = line[len("event:") :].strip()
        elif line.startswith("data:"):
            data.append(line[len("data:") :].strip())
    if event is not None and data:
        yield event, json.loads("\n".join(data))


@dataclass(frozen=True, slots=True)
class Answered:
    final: dict[str, Any] | None
    error: str | None
    tool_rounds: int
    seconds: float
    app_tid: str


class Api:
    def __init__(self, base_url: str, http: httpx.Client) -> None:
        self._base = base_url.rstrip("/")
        self._http = http

    def list_documents(self) -> list[dict[str, Any]]:
        response = self._http.get(f"{self._base}/documents")
        response.raise_for_status()
        return list(response.json())

    def get_document(self, document_id: str) -> dict[str, Any]:
        response = self._http.get(f"{self._base}/documents/{document_id}")
        response.raise_for_status()
        return dict(response.json())

    def upload(self, path: Path) -> dict[str, Any]:
        response = self._http.post(
            f"{self._base}/documents",
            files={"file": (path.name, path.read_bytes(), "application/pdf")},
        )
        response.raise_for_status()
        return dict(response.json())

    def ask(self, case: EvalCase, document_ids: Sequence[str]) -> Answered:
        app_tid = secrets.token_hex(16)  # 32 lowercase hex: the trace id in Langfuse
        body = {"question": case.question, "document_ids": list(document_ids)}
        started = time.perf_counter()
        final: dict[str, Any] | None = None
        error: str | None = None
        tool_rounds = 0
        with self._http.stream(
            "POST", f"{self._base}/chat", json=body, headers={"X-App-Tid": app_tid}
        ) as response:
            response.raise_for_status()
            for event, data in parse_sse(response.iter_lines()):
                if event == "step" and data.get("step") == "Reading the datasheets":
                    tool_rounds += 1
                elif event == "final":
                    final = data
                elif event == "error":
                    error = str(data.get("message", "error"))
        return Answered(final, error, tool_rounds, time.perf_counter() - started, app_tid)


def observe(answered: Answered, names: dict[str, str]) -> Observed:
    """Flatten one answer for scoring. `names` maps document ids to fixture file names."""
    final = answered.final or {}
    cited = tuple(
        (names.get(c["document_id"], c["document_id"]), int(c["page"]))
        for c in final.get("citations", [])
    )
    retrieved = tuple(
        (names.get(s["document_id"], s["document_id"]), int(page))
        for s in final.get("sources", [])
        for page in s["pages"]
    )
    return Observed(
        answer=str(final.get("text", "")),
        kind=str(final.get("kind", "error")),
        cited=cited,
        retrieved=retrieved,
        tool_calls=answered.tool_rounds,
        latency_s=answered.seconds,
    )


# ---- fixtures -----------------------------------------------------------------


def wait_ready(api: Api, document_id: str, timeout_s: float = READY_TIMEOUT_S) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while True:
        doc = api.get_document(document_id)
        if doc["status"] in ("ready", "failed"):
            return doc
        if time.monotonic() > deadline:
            raise TimeoutError(f"{doc['filename']} is still {doc['status']} after {timeout_s:.0f}s")
        time.sleep(POLL_S)


def ensure_documents(api: Api, needed: Iterable[str], fixtures: Path) -> dict[str, str | None]:
    """File name -> document id of a ready copy (None when it cannot be made ready)."""
    by_name: dict[str, dict[str, Any]] = {}
    for listed in api.list_documents():
        if listed["status"] == "ready" or listed["filename"] not in by_name:
            by_name[listed["filename"]] = listed
    ids: dict[str, str | None] = {}
    for name in sorted(set(needed)):
        doc = by_name.get(name)
        if doc is None:
            path = fixtures / name
            if not path.is_file():
                logger.warning("fixture %s is missing in %s: its cases are skipped", name, fixtures)
                ids[name] = None
                continue
            logger.info("uploading fixture %s", name)
            doc = api.upload(path)
        if doc["status"] != "ready":
            doc = wait_ready(api, doc["id"])
        if doc["status"] == "ready":
            ids[name] = doc["id"]
        else:
            logger.error("fixture %s failed to index: %s", name, doc.get("error"))
            ids[name] = None
    return ids


# ---- running and scoring ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CaseResult:
    case: EvalCase
    status: str  # "ok" | "error" | "skipped"
    scores: dict[str, float] = field(default_factory=dict)
    observed: Observed | None = None
    app_tid: str = ""
    message: str = ""


def run_case(
    api: Api, case: EvalCase, ids: dict[str, str | None], names: dict[str, str]
) -> CaseResult:
    missing = [d for d in case.documents if ids.get(d) is None]
    if missing:
        return CaseResult(case, "skipped", message=f"missing fixture {', '.join(missing)}")
    try:
        answered = api.ask(case, [str(ids[d]) for d in case.documents])
    except httpx.HTTPError as exc:
        logger.error("%s: request failed: %s", case.id, exc)
        return CaseResult(case, "error", message=str(exc))
    if answered.error is not None or answered.final is None:
        message = answered.error or "no final event"
        logger.error("%s: %s", case.id, message)
        return CaseResult(case, "error", app_tid=answered.app_tid, message=message)
    observed = observe(answered, names)
    return CaseResult(
        case,
        "ok",
        scores=score_case(case, observed),
        observed=observed,
        app_tid=answered.app_tid,
    )


def summarize(results: Sequence[CaseResult]) -> dict[str, dict[str, float]]:
    """Per set: the mean of each score over the cases where it applies, plus counts."""
    sets: dict[str, dict[str, float]] = {}
    for name in dict.fromkeys(r.case.set_name for r in results):
        rows = [r for r in results if r.case.set_name == name]
        ok = [r for r in rows if r.status == "ok"]
        row: dict[str, float] = {
            "questions": float(len(rows)),
            "ok": float(len(ok)),
            "errors": float(sum(r.status == "error" for r in rows)),
            "skipped": float(sum(r.status == "skipped" for r in rows)),
        }
        for column in COLUMNS:
            values = [r.scores[column] for r in ok if column in r.scores]
            row[column] = sum(values) / len(values) if values else float("nan")
        row["reject_hit"] = float(sum(r.scores.get("reject_hit", 0.0) for r in ok))
        sets[name] = row
    return sets


def render_table(results: Sequence[CaseResult]) -> str:
    def pct(value: float) -> str:
        return "-" if value != value else f"{value * 100:.0f}%"  # NaN: not applicable

    header = (
        f"{'set':<16}{'ok/all':>8}{'err':>5}{'skip':>6}{'retrieval':>11}{'page':>7}"
        f"{'answer':>8}{'not-found':>11}{'scope':>7}{'reject':>8}{'tools':>7}{'latency':>9}"
    )
    lines = [header, "-" * len(header)]
    for name, row in summarize(results).items():
        lines.append(
            f"{name:<16}{int(row['ok']):>4}/{int(row['questions']):<3}{int(row['errors']):>5}"
            f"{int(row['skipped']):>6}{pct(row['retrieval_hit']):>11}{pct(row['citation_page']):>7}"
            f"{pct(row['answer_match']):>8}{pct(row['not_found']):>11}{pct(row['scope']):>7}"
            f"{int(row['reject_hit']):>8}{row['tool_calls']:>7.1f}{row['latency_s']:>8.1f}s"
        )
    lines += ["", TARGET_TEXT]
    failed = [r for r in results if r.status != "ok"]
    for r in failed:
        lines.append(f"  {r.status:<8} {r.case.id}: {r.message}")
    return "\n".join(lines)


# ---- Langfuse -----------------------------------------------------------------


def sync_langfuse(settings: Settings, results: Sequence[CaseResult], run_name: str) -> None:
    """Datasets (one per set, items keyed by golden id), one experiment per set, and every
    score attached to the question's trace (trace id = the app_tid sent with the question)."""
    from langfuse import Langfuse  # only when tracing is on

    assert settings.langfuse_secret_key is not None  # noqa: S101 - Settings checked it
    client = Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key.get_secret_value(),
        base_url=settings.langfuse_base_url,
        environment=settings.langfuse_environment,
    )
    for set_name in dict.fromkeys(r.case.set_name for r in results):
        rows = [r for r in results if r.case.set_name == set_name]
        dataset = f"procurement-{set_name}"
        client.create_dataset(name=dataset)
        for r in rows:
            client.create_dataset_item(
                dataset_name=dataset,
                id=f"{dataset}:{r.case.id}",
                input={"question": r.case.question, "documents": list(r.case.documents)},
                expected_output={
                    "expect": list(r.case.expect),
                    "reject": list(r.case.reject),
                    "pages": list(r.case.pages),
                    "expect_not_found": r.case.expect_not_found,
                    "expect_refusal": r.case.expect_refusal,
                },
                metadata={"id": r.case.id},
            )
        ok = [r for r in rows if r.status == "ok" and r.observed is not None]
        answers = {r.case.id: r for r in ok}
        items: list[LocalExperimentItem] = [
            {
                "input": r.case.question,
                "expected_output": list(r.case.expect),
                "metadata": {"id": r.case.id},
            }
            for r in ok
        ]
        client.run_experiment(
            name=f"procurement-{set_name}",
            run_name=run_name,
            data=items,
            task=_recorded_answer(answers),
            evaluators=[_recorded_scores(answers)],
        )
        for r in ok:
            for name, value in r.scores.items():
                client.create_score(trace_id=r.app_tid, name=name, value=value)
    client.flush()


# The answers were produced by the run above; the experiment records them and their scores
# as computed by evaluation/scoring.py, so Langfuse shows exactly the numbers in the table.
def _recorded_answer(answers: dict[str, CaseResult]) -> Callable[..., dict[str, str]]:
    def task(*, item: dict[str, Any], **_: Any) -> dict[str, str]:
        result = answers[item["metadata"]["id"]]
        return {"answer": result.observed.answer if result.observed else ""}

    return task


def _recorded_scores(answers: dict[str, CaseResult]) -> Callable[..., list[Evaluation]]:
    from langfuse import Evaluation  # only when tracing is on

    def evaluate(*, metadata: dict[str, Any] | None, **_: Any) -> list[Evaluation]:
        result = answers[(metadata or {})["id"]]
        return [Evaluation(name=n, value=v) for n, v in result.scores.items()]

    return evaluate


# ---- command ------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the golden sets against the API.")
    parser.add_argument("--api", default=DEFAULT_API, help="API base URL, ending in /api")
    parser.add_argument("--set", action="append", dest="sets", help="only this set (repeatable)")
    parser.add_argument("--sets-dir", type=Path, default=SETS_DIR)
    parser.add_argument("--fixtures", type=Path, default=FIXTURES_DIR)
    parser.add_argument("--timeout", type=float, default=300.0, help="per request, seconds")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    settings = Settings()
    cases = [c for c in load_sets(args.sets_dir) if not args.sets or c.set_name in args.sets]
    if not cases:
        logger.error("no golden cases found in %s", args.sets_dir)
        return 2
    needed = {d for c in cases for d in c.documents}
    with httpx.Client(timeout=args.timeout) as http:
        api = Api(args.api, http)
        ids = ensure_documents(api, needed, args.fixtures)
        names = {str(v): k for k, v in ids.items() if v is not None}
        results = [run_case(api, case, ids, names) for case in cases]

    sys.stdout.write(render_table(results) + "\n")
    if settings.langfuse_enabled:
        run_name = f"eval-{time.strftime('%Y%m%d-%H%M%S')}"
        sync_langfuse(settings, results, run_name)
        sys.stdout.write(
            f"Langfuse experiments recorded as {run_name} at {settings.langfuse_base_url}\n"
        )
    return 1 if any(r.status == "error" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
