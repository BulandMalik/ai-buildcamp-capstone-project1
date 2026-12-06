"""Every SQL statement must start with `sql_comment()` (docs/architecture.md section 8).

The adapters hand SQL to psycopg only through `sql(...)`, which adds the comment. This
test reads the source and fails if any `.execute(...)` call passes something else, so a new
query cannot skip the comment unnoticed. The integration tests check the comment at run time.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from procurement_app.shared.telemetry import bind_app_tid, new_app_tid

SRC = Path(__file__).resolve().parents[3] / "src" / "procurement_app"
POSTGRES_ADAPTERS = sorted((SRC / "library/adapters/outbound/postgres").glob("*.py"))
PGVECTOR_ADAPTERS = sorted((SRC / "library/adapters/outbound/pgvector").glob("*.py"))
SQL_MODULES = [*POSTGRES_ADAPTERS, *PGVECTOR_ADAPTERS, SRC / "bootstrap" / "migrations.py"]


def _unwrapped_executes(source: str) -> list[int]:
    """Line numbers of `.execute(arg)` calls whose first argument is not `sql(...)`."""
    bad = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr != "execute":
                continue
            first = node.args[0] if node.args else None
            wrapped = (
                isinstance(first, ast.Call)
                and isinstance(first.func, ast.Name)
                and first.func.id == "sql"
            )
            if not wrapped:
                bad.append(node.lineno)
    return bad


def test_the_checker_sees_the_modules_it_should() -> None:
    names = {p.name for p in SQL_MODULES}
    assert {
        "documents.py",
        "job_queue.py",
        "sql.py",
        "migrations.py",
        "chunks.py",
        "keywords.py",
        "vector_index.py",
    } <= names
    execute_calls = sum(source.count(".execute(") for source in map(Path.read_text, SQL_MODULES))
    assert execute_calls >= 10


@pytest.mark.parametrize("module", SQL_MODULES, ids=lambda p: p.name)
def test_every_execute_goes_through_sql(module: Path) -> None:
    assert _unwrapped_executes(module.read_text()) == []


_OTHER_STATEMENT_APIS = {"executemany", "copy", "stream"}


@pytest.mark.parametrize("module", SQL_MODULES, ids=lambda p: p.name)
def test_no_other_psycopg_statement_api_bypasses_sql(module: Path) -> None:
    """`executemany`, `copy` and `stream` also send SQL; they must go through `sql()` too."""
    for node in ast.walk(ast.parse(module.read_text())):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr not in _OTHER_STATEMENT_APIS:
            continue
        first = node.args[0] if node.args else None
        assert (
            isinstance(first, ast.Call)
            and isinstance(first.func, ast.Name)
            and first.func.id == "sql"
        ), f"{module.name}:{node.lineno} {node.func.attr}() without sql()"


def test_only_the_sql_helper_calls_sql_comment() -> None:
    """Adapters never build the prefix by hand, so the one helper stays the only path."""
    callers = [p.name for p in SQL_MODULES if "sql_comment(" in p.read_text()]
    assert callers == ["sql.py"]


def test_the_checker_catches_a_bare_statement() -> None:
    assert _unwrapped_executes('conn.execute("SELECT 1")') == [1]
    assert _unwrapped_executes('conn.execute(f"SELECT {x}")') == [1]
    assert _unwrapped_executes('conn.execute(sql("SELECT 1"))') == []


def test_sql_prefixes_the_bound_app_tid() -> None:
    from procurement_app.library.adapters.outbound.postgres.sql import sql

    tid = new_app_tid()
    with bind_app_tid(tid):
        assert sql("SELECT 1") == f"/* app_tid='{tid}' */ SELECT 1"
    assert sql("SELECT 1") == "SELECT 1"  # nothing bound: no comment
