"""The one way to hand SQL to psycopg in this project.

Every statement starts with `sql_comment()` (`/* app_tid='...' */`), so Postgres logs and
`pg_stat_activity` show which transaction ran it. The argument is annotated
`LiteralString`, so strict checkers such as pyright reject statements built with f-strings
or `+`; values always travel as parameters (`%s`).
"""

from __future__ import annotations

from typing import LiteralString

from procurement_app.shared.telemetry import sql_comment


def sql(statement: LiteralString) -> LiteralString:
    """Prefix `statement` with the bound app_tid comment (empty when none is bound).

    The comment is validated hex (see `bind_app_tid`), so it cannot inject SQL.
    """
    return sql_comment() + statement
