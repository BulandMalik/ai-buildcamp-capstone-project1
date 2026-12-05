"""IsolatedParser against scripted child processes, and the child entry point itself."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import textwrap
import time
from collections.abc import Mapping
from pathlib import Path

import pytest

from procurement_app.bootstrap import parse_child
from procurement_app.library.adapters.outbound.docling.isolated import (
    CHILD_ENV_ALLOWLIST,
    IsolatedParser,
    child_environment,
)
from procurement_app.library.adapters.outbound.docling.options import docling_options
from procurement_app.library.application.ports import ParseFailedError, ParseTimeoutError
from procurement_app.library.domain.models import Element, ElementKind, ParsedDocument
from procurement_app.shared.kernel import BBox, Provenance
from procurement_app.shared.telemetry import bind_app_tid

OPTIONS = docling_options("auto", "rapidocr")

# The scripted children read the same argv the real one gets and write the same files.
PRELUDE = """
import json, os, sys, time
args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
def progress(done, total):
    with open(args["--progress"], "w") as f:
        json.dump({"pages_done": done, "pages_total": total}, f)
GOOD = {"page_count": 2, "elements": [{
    "kind": "text", "text": "hello", "label": None, "source": "text_layer",
    "section_path": [], "table": None,
    "provenance": [{"page": 1, "bbox": [0.1, 0.1, 0.9, 0.2]}]}]}
def write_result(data=GOOD):
    with open(args["--out"], "w") as f:
        json.dump(data, f)
"""


def child(tmp_path: Path, body: str) -> list[str]:
    script = tmp_path / "child.py"
    script.write_text(PRELUDE + textwrap.dedent(body))
    return [sys.executable, str(script)]


def parser(
    command: list[str], timeout_s: int = 20, environ: Mapping[str, str] | None = None
) -> IsolatedParser:
    return IsolatedParser(
        OPTIONS, command=command, timeout_s=timeout_s, environ=environ, poll_interval_s=0.05
    )


def test_a_good_child_result_is_decoded_and_progress_is_reported_in_order(tmp_path: Path) -> None:
    command = child(
        tmp_path,
        """
        progress(1, 2)
        time.sleep(0.3)
        progress(2, 2)
        time.sleep(0.3)
        write_result()
        """,
    )
    seen: list[tuple[int, int]] = []

    result = parser(command).parse(tmp_path / "in.pdf", lambda d, t: seen.append((d, t)))

    assert result.page_count == 2 and [e.text for e in result.elements] == ["hello"]
    assert seen == [(1, 2), (2, 2)]


def test_parse_works_without_a_progress_callback(tmp_path: Path) -> None:
    command = child(tmp_path, "progress(1, 2)\nwrite_result()")
    assert parser(command).parse(tmp_path / "in.pdf").page_count == 2


def test_the_child_gets_its_arguments_and_the_app_tid(tmp_path: Path) -> None:
    command = child(
        tmp_path,
        """
        assert args["--pdf"].endswith("in.pdf"), args
        assert json.loads(args["--options"])["ocr_engine"] == "rapidocr"
        data = dict(GOOD, page_count=7 if args.get("--app-tid") == "a" * 32 else 1)
        write_result(data)
        """,
    )
    with bind_app_tid("a" * 32):
        assert parser(command).parse(tmp_path / "in.pdf").page_count == 7


def test_the_child_environment_has_no_credentials(tmp_path: Path) -> None:
    command = child(
        tmp_path,
        """
        leaked = [k for k in os.environ if k.endswith("_KEY") or "DATABASE" in k or "SECRET" in k]
        write_result(dict(GOOD, page_count=1 + len(leaked)))
        """,
    )
    environ = {
        **os.environ,
        "AZURE_OPENAI_API_KEY": "sk-test",
        "PROCUREMENT_DATABASE_URL": "postgresql://u:p@h/db",
        "LANGFUSE_SECRET": "x",
    }
    assert parser(command, environ=environ).parse(tmp_path / "in.pdf").page_count == 1


def test_child_environment_keeps_only_the_allow_list() -> None:
    env = child_environment(
        {"PATH": "/bin", "OPENAI_API_KEY": "sk-test", "HF_HUB_OFFLINE": "1"}, "WARNING"
    )
    assert env == {"PATH": "/bin", "HF_HUB_OFFLINE": "1", "PROCUREMENT_LOG_LEVEL": "WARNING"}
    assert not any("KEY" in name or "URL" in name for name in CHILD_ENV_ALLOWLIST)


def test_a_child_that_runs_too_long_is_killed_and_reported_as_a_timeout(tmp_path: Path) -> None:
    marker = tmp_path / "survived"
    command = child(
        tmp_path,
        f"""
        time.sleep(30)
        open({str(marker)!r}, "w").close()
        """,
    )
    started = time.monotonic()
    with pytest.raises(ParseTimeoutError) as caught:
        parser(command, timeout_s=1).parse(tmp_path / "in.pdf")

    assert caught.value.timeout_s == 1
    assert time.monotonic() - started < 15
    assert not marker.exists()


def test_a_timed_out_child_s_grandchildren_are_killed_too(tmp_path: Path) -> None:
    pid_file = tmp_path / "grandchild.pid"
    command = child(
        tmp_path,
        f"""
        import subprocess
        grand = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        open({str(pid_file)!r}, "w").write(str(grand.pid))
        time.sleep(60)
        """,
    )
    with pytest.raises(ParseTimeoutError):
        parser(command, timeout_s=1).parse(tmp_path / "in.pdf")

    pid = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail("the grandchild process survived the kill")


@pytest.mark.parametrize("status", [1, 2, 137])
def test_a_failing_child_is_a_parse_failure_with_its_exit_status(
    tmp_path: Path, status: int
) -> None:
    command = child(tmp_path, f"sys.exit({status})")
    with pytest.raises(ParseFailedError, match=f"exit status {status}"):
        parser(command).parse(tmp_path / "in.pdf")


@pytest.mark.parametrize(
    "body",
    [
        "pass",  # exits 0 without a result
        'open(args["--out"], "w").write("not json")',
        'write_result({"page_count": 1, "elements": [{"kind": "banner"}]})',
        'write_result({"page_count": 1, "elements": [{"kind": "text", "text": "x", '
        '"provenance": [{"page": 1, "bbox": [0, 0, 5, 1]}]}]})',  # box outside [0, 1]
    ],
)
def test_an_invalid_result_is_a_parse_failure(tmp_path: Path, body: str) -> None:
    with pytest.raises(ParseFailedError):
        parser(child(tmp_path, body)).parse(tmp_path / "in.pdf")


def test_a_callback_that_raises_stops_and_kills_the_child(tmp_path: Path) -> None:
    marker = tmp_path / "survived"
    command = child(
        tmp_path,
        f"""
        progress(1, 2)
        time.sleep(30)
        open({str(marker)!r}, "w").close()
        """,
    )

    class StopError(Exception):
        pass

    def callback(done: int, total: int) -> None:
        raise StopError

    started = time.monotonic()
    with pytest.raises(StopError):
        parser(command).parse(tmp_path / "in.pdf", callback)
    assert time.monotonic() - started < 15
    assert not marker.exists()


def test_a_missing_executable_is_not_swallowed(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        parser(["/nonexistent/parser"]).parse(tmp_path / "in.pdf")


def test_the_work_directory_is_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[Path] = []
    real = tempfile.TemporaryDirectory

    def spy(*args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        directory = real(*args, **kwargs)  # type: ignore[call-overload]
        created.append(Path(directory.name))
        return directory

    monkeypatch.setattr(tempfile, "TemporaryDirectory", spy)
    parser(child(tmp_path, "write_result()")).parse(tmp_path / "in.pdf")
    assert created and not created[0].exists()


def test_a_timeout_below_one_second_is_refused() -> None:
    with pytest.raises(ValueError, match="timeout_s"):
        IsolatedParser(OPTIONS, command=["x"], timeout_s=0)


# ------------------------------------------------------------------ the child entry point


class FakeConverterModule:
    """Stands in for the Docling-dependent module, so the entry point runs without Docling."""

    def __init__(self, result: ParsedDocument | Exception) -> None:
        self.result = result
        self.calls: list[Path] = []

    def convert_pdf(self, pdf: Path, options: object, report) -> ParsedDocument:  # type: ignore[no-untyped-def]
        self.calls.append(pdf)
        report(1, 2)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def child_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(parse_child, "configure_logging", lambda level: None)
    (tmp_path / "in.pdf").write_bytes(b"%PDF-1.4")
    return tmp_path


def run_child(tmp_path: Path, options: str | None = None, pdf: str = "in.pdf") -> int:
    return parse_child.main(
        [
            "--pdf", str(tmp_path / pdf),
            "--out", str(tmp_path / "out.json"),
            "--progress", str(tmp_path / "progress.json"),
            "--options", options or OPTIONS.to_json(),
            "--app-tid", "b" * 32,
        ]
    )  # fmt: skip


def install(monkeypatch: pytest.MonkeyPatch, module: FakeConverterModule) -> None:
    monkeypatch.setitem(
        sys.modules, "procurement_app.library.adapters.outbound.docling.converter", module
    )


def test_the_entry_point_writes_the_result_and_progress(
    child_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    element = Element(ElementKind.TEXT, "hi", (Provenance(1, BBox(0, 0, 1, 1)),))
    module = FakeConverterModule(ParsedDocument(2, (element,)))
    install(monkeypatch, module)

    assert run_child(child_env) == 0

    assert json.loads((child_env / "progress.json").read_text()) == {
        "pages_done": 1,
        "pages_total": 2,
    }
    assert json.loads((child_env / "out.json").read_text())["elements"][0]["text"] == "hi"
    assert module.calls == [child_env / "in.pdf"]


def test_the_entry_point_returns_1_when_conversion_fails(
    child_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(monkeypatch, FakeConverterModule(RuntimeError("model crashed")))
    assert run_child(child_env) == 1
    assert not (child_env / "out.json").exists()


def test_the_entry_point_returns_2_for_a_missing_pdf_and_1_for_bad_options(
    child_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(monkeypatch, FakeConverterModule(ParsedDocument(1, ())))
    assert run_child(child_env, pdf="gone.pdf") == 2
    assert run_child(child_env, options="{}") == 1
    assert run_child(child_env, options=OPTIONS.to_json().replace("rapidocr", "vision_llm")) == 1
