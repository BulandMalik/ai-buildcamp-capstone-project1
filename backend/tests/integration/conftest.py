"""Fixtures for tests that need a real Postgres (`make test-integration`).

Run them with the database from `make dev-db`: the URL comes from the environment
(`scripts/with-dev-env.sh` sets `PROCUREMENT_DATABASE_URL`). To keep development data
safe, every test session creates a throwaway schema, applies the migrations there, points
`search_path` at it and drops it at the end. The dev tables are never touched.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from psycopg import Connection
from psycopg_pool import ConnectionPool

from procurement_app.bootstrap.migrations import run_migrations

# Read at import time: the unit-test conftest clears PROCUREMENT_* variables for each test.
DATABASE_URL = os.environ.get("PROCUREMENT_DATABASE_URL")
MIGRATIONS = Path(__file__).resolve().parents[3] / "db" / "migrations"


@pytest.fixture(scope="session")
def database_url() -> str:
    if not DATABASE_URL:
        pytest.fail(
            "PROCUREMENT_DATABASE_URL is not set. Start Postgres with `make dev-db` and run "
            "`make test-integration` (it sets the variable)."
        )
    return DATABASE_URL


def _search_path(schema: str) -> str:
    # `public` stays on the path: db/init installs the `vector` extension there.
    return f"-c search_path={schema},public"


@pytest.fixture(scope="session")
def make_schema(database_url: str) -> Iterator[Callable[[], str]]:
    """Create throwaway schemas on demand; all are dropped when the session ends."""
    created: list[str] = []

    def create() -> str:
        name = f"it_{uuid4().hex[:12]}"
        with psycopg.connect(database_url, autocommit=True) as conn:
            conn.execute(f"CREATE SCHEMA {name}")
        created.append(name)
        return name

    yield create
    with psycopg.connect(database_url, autocommit=True) as conn:
        for name in created:
            conn.execute(f"DROP SCHEMA IF EXISTS {name} CASCADE")


@pytest.fixture
def scratch_conn(database_url: str, make_schema: Callable[[], str]) -> Iterator[Connection[Any]]:
    """An autocommit connection into its own empty schema (for migration-runner tests)."""
    schema = make_schema()
    with psycopg.connect(database_url, autocommit=True, options=_search_path(schema)) as conn:
        yield conn


@pytest.fixture(scope="session")
def migrated_schema(database_url: str, make_schema: Callable[[], str]) -> str:
    schema = make_schema()
    with psycopg.connect(database_url, autocommit=True, options=_search_path(schema)) as conn:
        run_migrations(conn, MIGRATIONS)
    return schema


@pytest.fixture
def pool(database_url: str, migrated_schema: str) -> Iterator[ConnectionPool[Connection[Any]]]:
    """An autocommit pool (like the app's) on the migrated throwaway schema, tables empty."""
    with ConnectionPool[Connection[Any]](
        database_url,
        kwargs={"autocommit": True, "options": _search_path(migrated_schema)},
        min_size=1,
        max_size=8,
        open=True,
    ) as p:
        with p.connection() as conn:
            conn.execute("TRUNCATE documents, jobs CASCADE")
        yield p
