"""Apply the numbered SQL files in `db/migrations/` that have not run yet.

Used by the API (lifespan) and the worker at startup. A Postgres advisory lock serializes
them, so two processes starting together never apply the same file twice. Each file runs in
its own transaction together with its `schema_migrations` row. Forward-only: there is no
rollback; in development use `make unsetup ARGS=--volumes`.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import psycopg

from procurement_app.library.adapters.outbound.postgres.sql import sql
from procurement_app.shared.telemetry import bind_app_tid, current_or_new_app_tid

logger = logging.getLogger(__name__)

# Arbitrary constant shared by every process that migrates this database.
_LOCK_KEY = 7_340_001


def run_migrations(conn: psycopg.Connection[Any], directory: Path) -> list[str]:
    """Apply pending `NNNN_*.sql` files in name order; return the names applied now.

    `conn` must be in autocommit mode: the runner opens its own transaction per file.
    Raises FileNotFoundError when `directory` holds no migration files, because a wrong
    path would otherwise leave the database silently empty.
    """
    if not conn.autocommit:
        raise ValueError("run_migrations needs an autocommit connection")
    files = sorted(directory.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    if not files:
        raise FileNotFoundError(f"no NNNN_*.sql migration files in {directory}")

    applied: list[str] = []
    with bind_app_tid(current_or_new_app_tid()):
        conn.execute(sql("SELECT pg_advisory_lock(%s)"), (_LOCK_KEY,))
        try:
            conn.execute(
                sql(
                    "CREATE TABLE IF NOT EXISTS schema_migrations ("
                    "filename text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
                )
            )
            done = {r[0] for r in conn.execute(sql("SELECT filename FROM schema_migrations"))}
            for path in files:
                if path.name in done:
                    continue
                # Trusted text from the repository, not user input.
                script = path.read_text(encoding="utf-8")
                with conn.transaction():
                    conn.execute(sql(script))
                    conn.execute(
                        sql("INSERT INTO schema_migrations (filename) VALUES (%s)"),
                        (path.name,),
                    )
                applied.append(path.name)
                logger.info("applied migration %s", path.name)
        finally:
            conn.execute(sql("SELECT pg_advisory_unlock(%s)"), (_LOCK_KEY,))
    return applied


def migrate_database(database_url: str, directory: Path) -> list[str]:
    """Open a short-lived autocommit connection, run the pending migrations, close it."""
    with psycopg.connect(database_url, autocommit=True, connect_timeout=10) as conn:
        return run_migrations(conn, directory)
