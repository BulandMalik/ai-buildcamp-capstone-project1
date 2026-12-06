"""ChunkRepository on Postgres (table `chunks`, db/migrations/0003): the system of record
for chunk text and provenance. Vectors live in `chunk_vectors`, written by the VectorIndex
adapter; deleting a chunk deletes its vector (foreign key)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.errors import ForeignKeyViolation
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from procurement_app.library.adapters.outbound.postgres.sql import sql
from procurement_app.library.application.ports import DocumentGoneError
from procurement_app.library.domain.element_json import provenance_from_json, provenance_to_json
from procurement_app.library.domain.models import Chunk, ElementKind
from procurement_app.shared.kernel import ContentSource


class PgChunkRepository:
    """`replace` deletes and inserts in one transaction, so readers see the old chunks or
    the new ones, never half of each. The pool must hand out autocommit connections."""

    def __init__(self, pool: ConnectionPool[Connection[Any]]) -> None:
        self._pool = pool

    def replace(self, document_id: UUID, chunks: Sequence[Chunk]) -> None:
        rows = [
            (
                c.id,
                document_id,
                c.ordinal,
                c.kind.value,
                c.source.value,
                c.text,
                c.embed_text,
                list(c.section_path),
                Jsonb(provenance_to_json(c.provenance)),
            )
            for c in chunks
        ]
        try:
            with self._pool.connection() as conn, conn.transaction():
                conn.execute(sql("DELETE FROM chunks WHERE document_id = %s"), (document_id,))
                if rows:
                    with conn.cursor() as cursor:
                        cursor.executemany(
                            sql(
                                "INSERT INTO chunks (id, document_id, ordinal, kind, source,"
                                " text, embed_text, section_path, provenance)"
                                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                            ),
                            rows,
                        )
        except ForeignKeyViolation as exc:  # the document was deleted meanwhile
            raise DocumentGoneError(str(document_id)) from exc

    def get_many(self, chunk_ids: Sequence[UUID]) -> list[Chunk]:
        """Chunks for the ids that exist, in the order given."""
        if not chunk_ids:
            return []
        with self._pool.connection() as conn:
            rows = conn.execute(
                sql(
                    "SELECT id, document_id, ordinal, kind, source, text, embed_text,"
                    " section_path, provenance FROM chunks WHERE id = ANY(%s::uuid[])"
                ),
                (list(chunk_ids),),
            ).fetchall()
        found = {row[0]: _to_chunk(row) for row in rows}
        return [found[i] for i in chunk_ids if i in found]

    def delete_document(self, document_id: UUID) -> None:
        with self._pool.connection() as conn:
            conn.execute(sql("DELETE FROM chunks WHERE document_id = %s"), (document_id,))


def _to_chunk(row: tuple[Any, ...]) -> Chunk:
    chunk_id, document_id, ordinal, kind, source, text, embed_text, section_path, provenance = row
    return Chunk(
        id=chunk_id,
        document_id=document_id,
        ordinal=ordinal,
        kind=ElementKind(kind),
        text=text,
        embed_text=embed_text,
        provenance=provenance_from_json(provenance),
        section_path=tuple(section_path),
        source=ContentSource(source),
    )
