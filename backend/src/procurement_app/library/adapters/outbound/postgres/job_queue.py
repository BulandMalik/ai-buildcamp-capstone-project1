"""JobQueue on Postgres (table `jobs`, db/migrations/0001): `FOR UPDATE SKIP LOCKED` claims."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg_pool import ConnectionPool

from procurement_app.library.adapters.outbound.postgres.sql import sql
from procurement_app.library.application.ports import ClaimedJob

JOB_KIND = "ingest"


class PgJobQueue:
    """Several workers may call `claim_next` at once; each job goes to exactly one of them.

    A job still `running` after `stale_after_s` seconds belongs to a worker that died. It is
    claimed again while `attempts < max_attempts`; after that only `fail_abandoned` takes
    it, so a file that crashes the worker cannot crash-loop it. The pool must hand out
    autocommit connections, so each statement is its own transaction.
    """

    def __init__(
        self, pool: ConnectionPool[Connection[Any]], stale_after_s: float, *, max_attempts: int
    ) -> None:
        self._pool = pool
        self._stale_after_s = stale_after_s
        self._max_attempts = max_attempts

    def enqueue(self, document_id: UUID, app_tid: str) -> None:
        with self._pool.connection() as conn:
            conn.execute(
                sql("INSERT INTO jobs (document_id, kind, app_tid) VALUES (%s, %s, %s)"),
                (document_id, JOB_KIND, app_tid),
            )

    def claim_next(self) -> ClaimedJob | None:
        with self._pool.connection() as conn:
            row = conn.execute(
                sql(
                    "UPDATE jobs SET status = 'running', locked_at = now(),"
                    " attempts = attempts + 1"
                    " WHERE id = (SELECT id FROM jobs"
                    " WHERE status = 'queued'"
                    " OR (status = 'running'"
                    " AND locked_at < now() - make_interval(secs => %s)"
                    " AND attempts < %s)"
                    " ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)"
                    " RETURNING id, document_id, app_tid, attempts"
                ),
                (float(self._stale_after_s), self._max_attempts),
            ).fetchone()
        return ClaimedJob(*row) if row else None

    def fail_abandoned(self, error: str) -> list[ClaimedJob]:
        with self._pool.connection() as conn:
            rows = conn.execute(
                sql(
                    "UPDATE jobs SET status = 'failed', last_error = %s, locked_at = NULL"
                    " WHERE id IN (SELECT id FROM jobs"
                    " WHERE status = 'running'"
                    " AND locked_at < now() - make_interval(secs => %s)"
                    " AND attempts >= %s"
                    " FOR UPDATE SKIP LOCKED)"
                    " RETURNING id, document_id, app_tid, attempts"
                ),
                (error, float(self._stale_after_s), self._max_attempts),
            ).fetchall()
        return [ClaimedJob(*row) for row in rows]

    def complete(self, job_id: UUID) -> None:
        with self._pool.connection() as conn:
            conn.execute(
                sql("UPDATE jobs SET status = 'done', locked_at = NULL WHERE id = %s"),
                (job_id,),
            )

    def fail(self, job_id: UUID, error: str, *, retry: bool) -> None:
        status = "queued" if retry else "failed"
        with self._pool.connection() as conn:
            conn.execute(
                sql("UPDATE jobs SET status = %s, last_error = %s, locked_at = NULL WHERE id = %s"),
                (status, error, job_id),
            )
