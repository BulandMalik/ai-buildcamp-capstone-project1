"""DocumentRepository on Postgres (table `documents`, db/migrations/0001)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.errors import UniqueViolation
from psycopg_pool import ConnectionPool

from procurement_app.library.adapters.outbound.postgres.sql import sql
from procurement_app.library.application.ports import DuplicateDocumentError
from procurement_app.library.domain.models import Document, DocumentStatus

_SHA256_CONSTRAINT = "documents_sha256_key"

# Every SELECT below returns this column order; `_to_document` reads it by position.


def _to_document(row: tuple[Any, ...]) -> Document:
    document_id, filename, sha256, status, created_at, page_count, error, tid = row
    created: datetime = created_at
    return Document(
        id=document_id,
        filename=filename,
        sha256=sha256,
        status=DocumentStatus(status),
        created_at=created,
        page_count=page_count,
        error=error,
        created_app_tid=tid,
    )


class PgDocumentRepository:
    """Thin SQL layer: whole-aggregate upsert plus the lookups the use cases need.

    The pool must hand out autocommit connections (see `bootstrap/container.py`), so each
    statement is its own transaction.
    """

    def __init__(self, pool: ConnectionPool[Connection[Any]]) -> None:
        self._pool = pool

    def save(self, document: Document) -> None:
        try:
            with self._pool.connection() as conn:
                conn.execute(
                    sql(
                        "INSERT INTO documents (id, filename, sha256, status, created_at,"
                        " page_count, error, created_app_tid)"
                        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
                        " ON CONFLICT (id) DO UPDATE SET filename = EXCLUDED.filename,"
                        " sha256 = EXCLUDED.sha256, status = EXCLUDED.status,"
                        " page_count = EXCLUDED.page_count, error = EXCLUDED.error,"
                        " updated_at = now()"
                    ),
                    (
                        document.id,
                        document.filename,
                        document.sha256,
                        document.status.value,
                        document.created_at,
                        document.page_count,
                        document.error,
                        document.created_app_tid,
                    ),
                )
        except UniqueViolation as exc:
            if exc.diag.constraint_name != _SHA256_CONSTRAINT:
                raise
            raise DuplicateDocumentError(document.sha256) from exc

    def get(self, document_id: UUID) -> Document | None:
        with self._pool.connection() as conn:
            row = conn.execute(
                sql(
                    "SELECT id, filename, sha256, status, created_at, page_count, error,"
                    " created_app_tid FROM documents WHERE id = %s"
                ),
                (document_id,),
            ).fetchone()
        return _to_document(row) if row else None

    def find_by_sha256(self, sha256: str) -> Document | None:
        with self._pool.connection() as conn:
            row = conn.execute(
                sql(
                    "SELECT id, filename, sha256, status, created_at, page_count, error,"
                    " created_app_tid FROM documents WHERE sha256 = %s"
                ),
                (sha256,),
            ).fetchone()
        return _to_document(row) if row else None

    def list(self) -> list[Document]:
        with self._pool.connection() as conn:
            rows = conn.execute(
                sql(
                    "SELECT id, filename, sha256, status, created_at, page_count, error,"
                    " created_app_tid FROM documents ORDER BY created_at, id"
                )
            ).fetchall()
        return [_to_document(r) for r in rows]

    def delete(self, document_id: UUID) -> None:
        with self._pool.connection() as conn:
            conn.execute(sql("DELETE FROM documents WHERE id = %s"), (document_id,))
