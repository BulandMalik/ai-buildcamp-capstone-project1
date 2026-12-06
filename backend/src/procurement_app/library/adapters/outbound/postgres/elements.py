"""ElementRepository on Postgres (table `elements`, db/migrations/0002)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.errors import ForeignKeyViolation
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from procurement_app.library.adapters.outbound.postgres.sql import sql
from procurement_app.library.application.ports import DocumentGoneError
from procurement_app.library.domain.element_json import (
    provenance_from_json,
    provenance_to_json,
    table_from_json,
    table_to_json,
)
from procurement_app.library.domain.models import Element, ElementKind, StoredElement
from procurement_app.shared.kernel import ContentSource


class PgElementRepository:
    """Elements of a document, kept in reading order by `ordinal`.

    `replace` deletes and inserts in one transaction, so readers see the old elements or the
    new ones, never half of each. The pool must hand out autocommit connections.
    """

    def __init__(self, pool: ConnectionPool[Connection[Any]]) -> None:
        self._pool = pool

    def replace(self, document_id: UUID, elements: Sequence[Element]) -> None:
        rows = [
            (
                uuid4(),
                document_id,
                ordinal,
                e.kind.value,
                e.label,
                e.text,
                e.source.value,
                list(e.section_path),
                sorted({p.page for p in e.provenance}),
                Jsonb(provenance_to_json(e.provenance)),
                Jsonb(table_to_json(e.table)) if e.table is not None else None,
            )
            for ordinal, e in enumerate(elements)
        ]
        try:
            with self._pool.connection() as conn, conn.transaction():
                conn.execute(sql("DELETE FROM elements WHERE document_id = %s"), (document_id,))
                if rows:
                    with conn.cursor() as cursor:
                        cursor.executemany(
                            sql(
                                "INSERT INTO elements (id, document_id, ordinal, kind, label,"
                                " text, source, section_path, pages, provenance, table_data)"
                                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                            ),
                            rows,
                        )
        except ForeignKeyViolation as exc:  # the document was deleted meanwhile
            raise DocumentGoneError(str(document_id)) from exc

    def list(
        self,
        document_id: UUID,
        page: int | None = None,
        kinds: frozenset[ElementKind] | None = None,
    ) -> list[StoredElement]:
        with self._pool.connection() as conn:
            rows = conn.execute(
                sql(
                    "SELECT id, kind, label, text, source, section_path, provenance, table_data"
                    " FROM elements WHERE document_id = %s"
                    " AND (%s::int IS NULL OR %s::int = ANY(pages))"
                    " AND (%s::text[] IS NULL OR kind = ANY(%s::text[]))"
                    " ORDER BY ordinal"
                ),
                (
                    document_id,
                    page,
                    page,
                    sorted(k.value for k in kinds) if kinds is not None else None,
                    sorted(k.value for k in kinds) if kinds is not None else None,
                ),
            ).fetchall()
        return [_to_stored(row) for row in rows]


def _to_stored(row: tuple[Any, ...]) -> StoredElement:
    element_id, kind, label, text, source, section_path, provenance, table_data = row
    return StoredElement(
        element_id,
        Element(
            kind=ElementKind(kind),
            text=text,
            provenance=provenance_from_json(provenance),
            section_path=tuple(section_path),
            label=label,
            source=ContentSource(source),
            table=table_from_json(table_data),
        ),
    )
