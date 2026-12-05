"""DocumentParser that runs Docling in a child process per document.

Why a process: a hung native call cannot be killed from a thread, and an out-of-memory
kill would take the worker with it. The worker starts one child per document, waits at most
`timeout_s`, and kills the child's whole process group on timeout, crash or when the
progress callback raises (e.g. the document was deleted meanwhile).

The child gets its inputs as arguments (an argv list, never a shell), a scrubbed
environment without any API key or database URL, and returns JSON files. This module never
imports Docling: only the child does.
"""

from __future__ import annotations

import contextlib
import logging
import os
import signal
import subprocess
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from procurement_app.library.adapters.outbound.docling.codec import (
    InvalidParseResultError,
    decode_result,
    read_progress,
)
from procurement_app.library.adapters.outbound.docling.options import DoclingOptions
from procurement_app.library.application.ports import (
    ParseFailedError,
    ParseTimeoutError,
    ProgressCallback,
)
from procurement_app.library.domain.models import ParsedDocument
from procurement_app.shared.telemetry import current_app_tid

logger = logging.getLogger(__name__)

# The only variables the child inherits. No credentials: Docling needs none.
CHILD_ENV_ALLOWLIST = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "PYTHONPATH",
    "VIRTUAL_ENV",
    "DOCLING_ARTIFACTS_PATH",
    "HF_HUB_OFFLINE",
    "HF_HOME",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "TOKENIZERS_PARALLELISM",
)
_KILL_WAIT_S = 10


def child_environment(environ: Mapping[str, str], log_level: str) -> dict[str, str]:
    """The scrubbed environment for the child: allow-listed variables only."""
    env = {k: environ[k] for k in CHILD_ENV_ALLOWLIST if k in environ}
    env["PROCUREMENT_LOG_LEVEL"] = log_level
    return env


class IsolatedParser:
    """Implements `DocumentParser` by running `command` as a child process.

    `command` is the argv prefix of the child entry point (for the real one,
    `[sys.executable, "-m", "procurement_app.bootstrap.parse_child"]`); this class appends
    `--pdf`, `--out`, `--progress`, `--options` and `--app-tid`.
    """

    def __init__(
        self,
        options: DoclingOptions,
        *,
        command: Sequence[str],
        timeout_s: int,
        environ: Mapping[str, str] | None = None,
        log_level: str = "INFO",
        poll_interval_s: float = 0.5,
    ) -> None:
        if timeout_s < 1:
            raise ValueError("timeout_s must be >= 1")
        self._options = options
        self._command = list(command)
        self._timeout_s = timeout_s
        self._environ = environ
        self._log_level = log_level
        self._poll_s = poll_interval_s

    def parse(self, pdf_path: Path, on_progress: ProgressCallback | None = None) -> ParsedDocument:
        with tempfile.TemporaryDirectory(prefix="parse-") as work:
            out, progress = Path(work, "result.json"), Path(work, "progress.json")
            argv = [
                *self._command,
                "--pdf",
                str(pdf_path),
                "--out",
                str(out),
                "--progress",
                str(progress),
                "--options",
                self._options.to_json(),
            ]
            if tid := current_app_tid():
                argv += ["--app-tid", tid]
            returncode = self._run(argv, progress, on_progress)
            if returncode != 0:
                raise ParseFailedError(f"the parser process ended with exit status {returncode}")
            try:
                return decode_result(out)
            except InvalidParseResultError as exc:
                raise ParseFailedError(str(exc)) from exc

    def _run(self, argv: list[str], progress: Path, on_progress: ProgressCallback | None) -> int:
        environ = os.environ if self._environ is None else self._environ
        process = subprocess.Popen(  # noqa: S603  (argv list, scrubbed env, no shell)
            argv,
            env=child_environment(environ, self._log_level),
            stdin=subprocess.DEVNULL,
            start_new_session=True,  # own process group, so the kill reaches grandchildren
        )
        try:
            return self._wait(process, progress, on_progress)
        finally:
            _kill(process)

    def _wait(
        self, process: subprocess.Popen[bytes], progress: Path, on_progress: ProgressCallback | None
    ) -> int:
        deadline = time.monotonic() + self._timeout_s
        last: tuple[int, int] | None = None
        while True:
            try:
                returncode: int | None = process.wait(timeout=self._poll_s)
            except subprocess.TimeoutExpired:
                returncode = None
            current = read_progress(progress)
            if current is not None and current != last and on_progress is not None:
                last = current
                on_progress(*current)
            if returncode is not None:
                return returncode
            if time.monotonic() >= deadline:
                logger.error("parser exceeded %d s; killing it", self._timeout_s)
                raise ParseTimeoutError(self._timeout_s)


def _kill(process: subprocess.Popen[bytes]) -> None:
    """Make sure no part of the child outlives the call (no-op when it already exited, so a
    reused process id is never signalled)."""
    if process.poll() is not None:
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    try:
        process.wait(timeout=_KILL_WAIT_S)
    except subprocess.TimeoutExpired:  # pragma: no cover  (SIGKILL cannot be ignored)
        logger.error("parser process %d did not exit after SIGKILL", process.pid)
