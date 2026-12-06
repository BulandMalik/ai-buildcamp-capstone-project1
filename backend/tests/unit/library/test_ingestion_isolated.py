"""The worker use case with the real IsolatedParser and scripted child processes.

The parser tests prove the child is killed; the ingestion tests prove what a parser error
does to the document. These join the two: a child that crashes or hangs must end as a
`failed` document and a final job, while the same worker goes on with the next job.
"""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import pytest

from procurement_app.bootstrap import parse_child
from procurement_app.library.adapters.outbound.docling.isolated import IsolatedParser
from procurement_app.library.adapters.outbound.docling.options import docling_options
from procurement_app.library.application.ingestion import PARSE_FAILED, ProcessNextJob
from procurement_app.library.domain.models import (
    Document,
    DocumentStatus,
    Element,
    ElementKind,
    ParsedDocument,
)
from procurement_app.shared import kpis
from procurement_app.shared.kernel import BBox, Provenance
from procurement_app.shared.telemetry import current_app_tid
from tests.fakes import FakeDocumentRepository
from tests.unit.library.test_ingestion import Env

PRELUDE = """
import json, os, signal, sys, time
args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
def progress(done, total):
    with open(args["--progress"], "w") as f:
        json.dump({"pages_done": done, "pages_total": total}, f)
def write_result():
    with open(args["--out"], "w") as f:
        json.dump({"page_count": 1, "elements": [{
            "kind": "text", "text": "ok", "label": None, "source": "text_layer",
            "section_path": [], "table": None,
            "provenance": [{"page": 1, "bbox": [0.1, 0.1, 0.9, 0.2]}]}]}, f)
"""


class ProgressRecordingRepo(FakeDocumentRepository):
    def __init__(self) -> None:
        super().__init__()
        self.progress: list[tuple[int, int]] = []

    def update(self, document: Document) -> bool:
        if document.progress is not None:
            self.progress.append((document.progress.pages_done, document.progress.pages_total))
        return super().update(document)


def isolated_env(tmp_path: Path, body: str, timeout_s: int = 20) -> Env:
    script = tmp_path / "child.py"
    script.write_text(PRELUDE + textwrap.dedent(body))
    env = Env(ProgressRecordingRepo(), max_attempts=3)
    parser = IsolatedParser(
        docling_options("auto", "rapidocr"),
        command=[sys.executable, str(script)],
        timeout_s=timeout_s,
        poll_interval_s=0.05,
    )
    env.worker = ProcessNextJob(
        env.repo,
        env.queue,
        parser,
        env.elements,
        env.blobs,
        env.chunks,
        env.vectors,
        env.keywords,
        env.embedder,
        env.telemetry,
        max_attempts=3,
    )
    return env


def test_a_crashing_child_fails_its_document_and_the_worker_goes_on(tmp_path: Path) -> None:
    crashed_once = tmp_path / "crashed-once"
    env = isolated_env(
        tmp_path,
        f"""
        marker = {str(crashed_once)!r}
        if not os.path.exists(marker):
            open(marker, "w").close()
            os.kill(os.getpid(), signal.SIGKILL)  # what an out-of-memory kill looks like
        write_result()
        """,
    )
    first, second = env.add(), env.add()

    assert env.worker.run_once() is True
    assert env.worker.run_once() is True

    failed, ready = env.repo.get(first.id), env.repo.get(second.id)
    assert failed is not None and failed.status is DocumentStatus.FAILED
    assert failed.error == PARSE_FAILED
    assert env.queue.of(first.id)[0].status == "failed"  # final: never retried
    assert env.queue.of(first.id)[0].attempts == 1
    assert ready is not None and ready.status is DocumentStatus.READY
    assert [s.element.text for s in env.elements.list(second.id)] == ["ok"]
    assert env.outcomes() == [
        {"kind": "ingest", "outcome": "failure", "error_type": "ParseFailedError"},
        {"kind": "ingest", "outcome": "success"},
    ]


def test_a_hanging_child_is_killed_and_the_document_fails_with_the_timeout_message(
    tmp_path: Path,
) -> None:
    survived = tmp_path / "survived"
    env = isolated_env(
        tmp_path,
        f"""
        progress(1, 4)
        time.sleep(30)
        open({str(survived)!r}, "w").close()
        """,
        timeout_s=1,
    )
    doc = env.add()

    assert env.worker.run_once() is True

    failed = env.repo.get(doc.id)
    assert failed is not None and failed.status is DocumentStatus.FAILED
    assert failed.error == "parsing took longer than 1 minute and was stopped"
    assert isinstance(env.repo, ProgressRecordingRepo) and env.repo.progress == [(1, 4)]
    assert failed.progress is None  # no stale "1/4 pages" on a failed document
    assert not survived.exists()  # the child was killed, not left running
    job = env.queue.of(doc.id)[0]
    assert job.status == "failed" and job.attempts == 1
    assert env.telemetry.labels_of(kpis.INGEST_STAGE_RUNS) == [
        {"stage": "parse", "outcome": "failure", "error_type": "ParseTimeoutError"}
    ]
    assert env.worker.run_once() is False  # nothing left to retry


def test_nul_characters_never_reach_storage_or_metadata() -> None:
    env = Env()
    box = (Provenance(1, BBox(0.1, 0.9, 0.5, 0.99)),)
    env.parser.result = ParsedDocument(
        page_count=1,
        elements=(
            Element(ElementKind.TEXT, "Rev.\x00 6", box, section_path=("S\x00",), label="L\x00"),
        ),
    )
    doc = env.add(page_count=1)

    env.worker.run_once()

    ready = env.repo.get(doc.id)
    assert ready is not None and ready.status is DocumentStatus.READY
    [stored] = env.elements.list(doc.id)
    e = stored.element
    assert "\x00" not in e.text + (e.label or "") + "".join(e.section_path)
    assert ready.metadata.revision == "Rev. 6"


def test_the_child_converts_with_the_jobs_app_tid_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str | None] = []

    class Converter:
        @staticmethod
        def convert_pdf(pdf: Path, options: object, report: object) -> ParsedDocument:
            seen.append(current_app_tid())  # every log record is stamped with this
            return ParsedDocument(1, ())

    monkeypatch.setattr(parse_child, "configure_logging", lambda level: None)
    monkeypatch.setitem(
        sys.modules, "procurement_app.library.adapters.outbound.docling.converter", Converter
    )
    (tmp_path / "in.pdf").write_bytes(b"%PDF-1.4")
    tid = "c" * 32

    status = parse_child.main(
        [
            "--pdf", str(tmp_path / "in.pdf"),
            "--out", str(tmp_path / "out.json"),
            "--progress", str(tmp_path / "progress.json"),
            "--options", docling_options("auto", "rapidocr").to_json(),
            "--app-tid", tid,
        ]
    )  # fmt: skip

    assert status == 0 and seen == [tid]
    assert json.loads((tmp_path / "out.json").read_text())["page_count"] == 1
    assert current_app_tid() != tid  # unbound again after the run
