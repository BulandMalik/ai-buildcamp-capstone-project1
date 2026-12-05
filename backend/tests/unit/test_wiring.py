"""Composition root and entry points: wired correctly, and no side effects without a database."""

from __future__ import annotations

import signal
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from procurement_app.bootstrap import main as main_module
from procurement_app.bootstrap import worker as worker_module
from procurement_app.bootstrap.container import build_container
from procurement_app.bootstrap.main import create_app
from procurement_app.bootstrap.settings import Settings
from procurement_app.library.adapters.outbound.docling.options import UnsupportedOcrEngineError

BACKEND = Path(__file__).resolve().parents[2]


@dataclass
class FakePool:
    events: list[str]

    def open(self, *, wait: bool = False, timeout: float = 30) -> None:
        assert wait
        self.events.append("pool.open")

    def close(self) -> None:
        self.events.append("pool.close")


def recording_migrate(events: list[str]) -> Callable[[str, Path], list[str]]:
    def migrate(url: str, directory: Path) -> list[str]:
        events.append("migrate")
        return []

    return migrate


def test_building_the_container_does_not_connect() -> None:
    container = build_container(Settings(_env_file=None))
    assert container.library.pool.closed  # opened later by the lifespan or the worker
    assert container.settings.stale_after_s == container.settings.parse_timeout_s + 300


@pytest.mark.parametrize("engine", ["vision_llm", "azure_document_intelligence"])
def test_an_ocr_engine_without_parser_support_stops_startup_with_a_clear_error(
    engine: str,
) -> None:
    settings = Settings(
        _env_file=None,
        ocr_engine=engine,
        allow_external_models=True,
        azure_document_intelligence_endpoint="https://example.invalid",
        azure_document_intelligence_key="di-test",
    )
    with pytest.raises(UnsupportedOcrEngineError, match="not available yet"):
        build_container(settings)


def test_the_parser_runs_as_a_child_process_and_the_api_never_imports_docling() -> None:
    code = (
        "import sys; from procurement_app.bootstrap.main import create_app;"
        " from procurement_app.bootstrap.container import build_container;"
        " from procurement_app.bootstrap.settings import Settings;"
        " create_app(build_container(Settings(_env_file=None)));"
        " assert not [m for m in sys.modules if m == 'docling' or m.startswith('docling.')];"
        " assert 'procurement_app.library.adapters.outbound.docling.converter'"
        " not in sys.modules"
    )
    result = subprocess.run(  # noqa: S603  (fixed argv, no shell)
        [sys.executable, "-c", code],
        cwd=BACKEND,
        env={
            "PYTHONPATH": str(BACKEND / "src"),
            "PROCUREMENT_LLM_PROVIDER": "ollama",
            "PROCUREMENT_EMBEDDING_PROVIDER": "ollama",
        },
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr


def test_documents_routes_are_mounted() -> None:
    app = create_app(build_container(Settings(_env_file=None)))
    paths = set(app.openapi()["paths"])
    assert {
        "/api/documents",
        "/api/documents/{document_id}/file",
        "/api/documents/{document_id}/elements",
    } <= paths


def test_lifespan_migrates_then_opens_the_pool_and_closes_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    monkeypatch.setattr(main_module, "migrate_database", recording_migrate(events))
    container = build_container(Settings(_env_file=None))
    container = replace(container, library=replace(container.library, pool=FakePool(events)))  # type: ignore[arg-type]

    with TestClient(create_app(container), base_url="http://localhost") as client:
        assert events == ["migrate", "pool.open"]
        assert client.get("/api/health").status_code == 200
    assert events == ["migrate", "pool.open", "pool.close"]


def test_worker_main_migrates_runs_and_stops_on_sigterm(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    container = build_container(Settings(_env_file=None))
    container = replace(container, library=replace(container.library, pool=FakePool(events)))  # type: ignore[arg-type]
    seen: dict[str, Any] = {}

    def fake_run_worker(process: object, stop: threading.Event, poll_s: float) -> None:
        events.append("run")
        seen.update(process=process, poll_s=poll_s, before=stop.is_set())
        signal.raise_signal(signal.SIGTERM)
        seen["after"] = stop.is_set()

    monkeypatch.setattr(worker_module, "build_container", lambda: container)
    monkeypatch.setattr(worker_module, "migrate_database", recording_migrate(events))
    monkeypatch.setattr(worker_module, "run_worker", fake_run_worker)
    previous = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        assert worker_module.main([]) == 0
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)

    assert events == ["migrate", "pool.open", "run", "pool.close"]
    assert seen["process"] is container.library.process_next_job
    assert seen["poll_s"] == container.settings.worker_poll_interval_s
    assert seen["before"] is False and seen["after"] is True


def test_worker_module_help_has_no_side_effects() -> None:
    """`--help` must print usage and exit before reading settings or touching a database."""
    result = subprocess.run(
        [sys.executable, "-m", "procurement_app.bootstrap.worker", "--help"],
        cwd=BACKEND,
        env={"PYTHONPATH": str(BACKEND / "src")},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "ingestion jobs" in result.stdout


def test_worker_and_upload_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Settings(_env_file=None)
    assert s.worker_poll_interval_s == 2.0 and s.job_max_attempts == 2
    assert s.migrations_dir == Path("../db/migrations")
    assert s.max_upload_bytes == 100 * 1024 * 1024

    monkeypatch.setenv("PROCUREMENT_JOB_STALE_AFTER_S", "90")
    monkeypatch.setenv("PROCUREMENT_MAX_UPLOAD_MB", "5")
    monkeypatch.setenv("PROCUREMENT_MIGRATIONS_DIR", "/app/db/migrations")
    s = Settings(_env_file=None)
    assert s.stale_after_s == 90 and s.max_upload_bytes == 5 * 1024 * 1024
    assert s.migrations_dir == Path("/app/db/migrations")


@pytest.mark.parametrize(
    "env",
    [
        {"JOB_MAX_ATTEMPTS": "0"},
        {"WORKER_POLL_INTERVAL_S": "0"},
        {"JOB_STALE_AFTER_S": "0"},
    ],
)
def test_invalid_worker_settings_are_rejected(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    for key, value in env.items():
        monkeypatch.setenv(f"PROCUREMENT_{key}", value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
