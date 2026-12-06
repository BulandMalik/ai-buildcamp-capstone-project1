"""DocumentRepository on Postgres (table `documents`, db/migrations/0001 and 0002)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, LiteralString
from uuid import UUID

from psycopg import Connection
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from procurement_app.library.adapters.outbound.postgres.sql import sql
from procurement_app.library.application.ports import DuplicateDocumentError
from procurement_app.library.domain.models import (
    Document,
    DocumentMetadata,
    DocumentStatus,
    IndexingStep,
    ParseProgress,
)

_SHA256_CONSTRAINT = "documents_sha256_key"

# Every SELECT below returns these columns, in this order; `_to_document` reads by position.
_SELECT: LiteralString = (
    "SELECT id, filename, sha256, status, created_at, page_count, error, created_app_tid,"
    " manufacturer, part_family, document_number, revision, published, stage_progress"
    " FROM documents"
)


def _to_document(row: tuple[Any, ...]) -> Document:
    (
        document_id,
        filename,
        sha256,
        status,
        created_at,
        page_count,
        error,
        tid,
        manufacturer,
        part_family,
        document_number,
        revision,
        published,
        stage_progress,
    ) = row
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
        metadata=DocumentMetadata(manufacturer, part_family, document_number, revision, published),
        progress=_progress_from_json(stage_progress),
        step=_step_from_json(stage_progress),
        failed_stage=_failed_stage_from_json(stage_progress),
    )


def _progress_from_json(data: Any) -> ParseProgress | None:
    if not isinstance(data, dict) or "pages_done" not in data:
        return None
    return ParseProgress(int(data["pages_done"]), int(data["pages_total"]))


def _step_from_json(data: Any) -> IndexingStep | None:
    value = data.get("step") if isinstance(data, dict) else None
    try:
        return IndexingStep(value) if value is not None else None
    except ValueError:  # written by a newer version
        return None


def _failed_stage_from_json(data: Any) -> str | None:
    value = data.get("failed_stage") if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


def _progress_to_json(document: Document) -> Jsonb:
    """`stage_progress` holds only the keys that apply; `{}` for an idle document."""
    data: dict[str, Any] = {}
    if document.progress is not None:
        data.update(
            stage=document.status.value,
            pages_done=document.progress.pages_done,
            pages_total=document.progress.pages_total,
        )
    if document.step is not None:
        data["step"] = document.step.value
    if document.failed_stage is not None:
        data["failed_stage"] = document.failed_stage
    return Jsonb(data)


def _values(document: Document) -> tuple[Any, ...]:
    m = document.metadata
    return (
        document.filename,
        document.sha256,
        document.status.value,
        document.page_count,
        document.error,
        m.manufacturer,
        m.part_family,
        m.document_number,
        m.revision,
        m.published,
        _progress_to_json(document),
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
                        "INSERT INTO documents (id, created_at, created_app_tid, filename,"
                        " sha256, status, page_count, error, manufacturer, part_family,"
                        " document_number, revision, published, stage_progress)"
                        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                        " ON CONFLICT (id) DO UPDATE SET filename = EXCLUDED.filename,"
                        " sha256 = EXCLUDED.sha256, status = EXCLUDED.status,"
                        " page_count = EXCLUDED.page_count, error = EXCLUDED.error,"
                        " manufacturer = EXCLUDED.manufacturer,"
                        " part_family = EXCLUDED.part_family,"
                        " document_number = EXCLUDED.document_number,"
                        " revision = EXCLUDED.revision, published = EXCLUDED.published,"
                        " stage_progress = EXCLUDED.stage_progress, updated_at = now()"
                    ),
                    (
                        document.id,
                        document.created_at,
                        document.created_app_tid,
                        *_values(document),
                    ),
                )
        except UniqueViolation as exc:
            if exc.diag.constraint_name != _SHA256_CONSTRAINT:
                raise
            raise DuplicateDocumentError(document.sha256) from exc

    def update(self, document: Document) -> bool:
        with self._pool.connection() as conn:
            cursor = conn.execute(
                sql(
                    "UPDATE documents SET filename = %s, sha256 = %s, status = %s,"
                    " page_count = %s, error = %s, manufacturer = %s, part_family = %s,"
                    " document_number = %s, revision = %s, published = %s,"
                    " stage_progress = %s, updated_at = now() WHERE id = %s"
                ),
                (*_values(document), document.id),
            )
            return cursor.rowcount > 0

    def get(self, document_id: UUID) -> Document | None:
        with self._pool.connection() as conn:
            row = conn.execute(
                sql(_SELECT + " WHERE id = %s"),
                (document_id,),
            ).fetchone()
        return _to_document(row) if row else None

    def find_by_sha256(self, sha256: str) -> Document | None:
        with self._pool.connection() as conn:
            row = conn.execute(
                sql(_SELECT + " WHERE sha256 = %s"),
                (sha256,),
            ).fetchone()
        return _to_document(row) if row else None

    def list(self) -> list[Document]:
        with self._pool.connection() as conn:
            rows = conn.execute(sql(_SELECT + " ORDER BY created_at, id")).fetchall()
        return [_to_document(r) for r in rows]

    def delete(self, document_id: UUID) -> None:
        with self._pool.connection() as conn:
            conn.execute(sql("DELETE FROM documents WHERE id = %s"), (document_id,))
