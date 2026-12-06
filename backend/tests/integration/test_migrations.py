from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg import Connection

from procurement_app.bootstrap.migrations import run_migrations
from procurement_app.shared.telemetry import bind_app_tid, new_app_tid
from tests.integration.conftest import MIGRATIONS

pytestmark = pytest.mark.integration


def applied(conn: Connection[Any]) -> list[str]:
    rows = conn.execute("SELECT filename FROM schema_migrations ORDER BY filename").fetchall()
    return [r[0] for r in rows]


def current_schema(conn: Connection[Any]) -> str:
    row = conn.execute("SELECT current_schema()").fetchone()
    assert row is not None
    return str(row[0])


def tables(conn: Connection[Any]) -> set[str]:
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()"
    ).fetchall()
    return {r[0] for r in rows}


def test_migrations_apply_once_and_the_second_run_is_a_noop(scratch_conn: Connection[Any]) -> None:
    first = run_migrations(scratch_conn, MIGRATIONS)
    second = run_migrations(scratch_conn, MIGRATIONS)

    assert first and first[0] == "0001_documents_jobs.sql"
    assert second == []
    assert applied(scratch_conn) == first
    assert {"documents", "jobs", "chunks", "chunk_vectors"} <= tables(scratch_conn)


def test_two_runners_starting_together_apply_each_file_once(
    database_url: str, scratch_conn: Connection[Any]
) -> None:
    options = f"-c search_path={current_schema(scratch_conn)},public"
    results: list[list[str]] = []
    barrier = threading.Barrier(2)

    def runner() -> None:
        with psycopg.connect(database_url, autocommit=True, options=options) as conn:
            barrier.wait()
            results.append(run_migrations(conn, MIGRATIONS))

    threads = [threading.Thread(target=runner) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    # One runner applied the files, the other found them done: no duplicate-table error.
    assert sorted(len(r) > 0 for r in results) == [False, True]
    assert applied(scratch_conn) == next(r for r in results if r)


def test_failed_migration_rolls_back_and_keeps_earlier_ones(
    scratch_conn: Connection[Any], tmp_path: Path
) -> None:
    (tmp_path / "0001_ok.sql").write_text("CREATE TABLE ok_table (id int);")
    (tmp_path / "0002_bad.sql").write_text(
        "CREATE TABLE half_done (id int); INSERT INTO missing_table VALUES (1);"
    )

    with pytest.raises(psycopg.errors.UndefinedTable):
        run_migrations(scratch_conn, tmp_path)

    assert applied(scratch_conn) == ["0001_ok.sql"]
    assert "ok_table" in tables(scratch_conn) and "half_done" not in tables(scratch_conn)
    # The advisory lock was released: a second run can take it (and fails the same way).
    with pytest.raises(psycopg.errors.UndefinedTable):
        run_migrations(scratch_conn, tmp_path)


def test_new_files_are_applied_in_name_order(scratch_conn: Connection[Any], tmp_path: Path) -> None:
    (tmp_path / "0002_second.sql").write_text("CREATE TABLE b (id int REFERENCES a (id));")
    (tmp_path / "0001_first.sql").write_text("CREATE TABLE a (id int PRIMARY KEY);")
    assert run_migrations(scratch_conn, tmp_path) == ["0001_first.sql", "0002_second.sql"]
    (tmp_path / "0003_third.sql").write_text("CREATE TABLE c (id int);")
    assert run_migrations(scratch_conn, tmp_path) == ["0003_third.sql"]


def test_empty_or_missing_folder_is_an_error(scratch_conn: Connection[Any], tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        run_migrations(scratch_conn, tmp_path)
    with pytest.raises(FileNotFoundError):
        run_migrations(scratch_conn, tmp_path / "does-not-exist")


def test_connection_must_be_autocommit(database_url: str, tmp_path: Path) -> None:
    with psycopg.connect(database_url) as conn, pytest.raises(ValueError, match="autocommit"):
        run_migrations(conn, MIGRATIONS)


def test_runner_statements_carry_the_app_tid_comment(
    database_url: str, scratch_conn: Connection[Any]
) -> None:
    seen: list[str] = []

    class Recording(psycopg.Cursor[Any]):
        def execute(self, query: Any, *args: Any, **kwargs: Any) -> Any:
            seen.append(query if isinstance(query, str) else str(query))
            return super().execute(query, *args, **kwargs)

    tid = new_app_tid()
    with (
        bind_app_tid(tid),
        psycopg.connect(
            database_url,
            autocommit=True,
            options=f"-c search_path={current_schema(scratch_conn)},public",
            cursor_factory=Recording,
        ) as conn,
    ):
        run_migrations(conn, MIGRATIONS)

    assert seen and all(q.startswith(f"/* app_tid='{tid}' */ ") for q in seen)
