"""VectorIndex on pgvector (table `chunk_vectors`, db/migrations/0003; HNSW, cosine).

Ids and vectors only: no text, no metadata filtering beyond the document ids the port
defines. Vectors travel as `[x, y, ...]` text cast with `::vector`, so any connection pool
works without registering pgvector's psycopg adapter. `score` is the cosine similarity
(`1 - distance`), higher is better. The pool must hand out autocommit connections.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.errors import ForeignKeyViolation
from psycopg_pool import ConnectionPool

from procurement_app.library.adapters.outbound.postgres.sql import sql
from procurement_app.library.application.ports import DocumentGoneError, Ranked
from procurement_app.shared import kpis
from procurement_app.shared.telemetry import NoopTelemetry, Telemetry, measured

STORE = "pgvector"
# pgvector 0.8 scans more of the HNSW index when a filter (our document ids) hides most of
# the nearest neighbours, so a selective filter still returns `limit` rows.
ITERATIVE_SCAN_SINCE = (0, 8)


class PgVectorIndex:
    def __init__(
        self,
        pool: ConnectionPool[Connection[Any]],
        telemetry: Telemetry | None = None,
        *,
        dimension: int = 1024,
    ) -> None:
        self._pool = pool
        self._t = telemetry or NoopTelemetry()
        self._dimension = dimension
        self._iterative_scan: bool | None = None  # decided on the first search

    def upsert(
        self,
        document_id: UUID,
        chunk_ids: Sequence[UUID],
        vectors: Sequence[Sequence[float]],
        embedding_model: str,
    ) -> None:
        if len(chunk_ids) != len(vectors):
            raise ValueError("chunk_ids and vectors differ in length")
        rows = [
            (chunk_id, document_id, self._literal(vector), embedding_model)
            for chunk_id, vector in zip(chunk_ids, vectors, strict=True)
        ]
        with measured(self._t, kpis.VECTOR_OPS, store=STORE, op="upsert"):
            try:
                with self._pool.connection() as conn, conn.transaction():
                    conn.execute(
                        sql("DELETE FROM chunk_vectors WHERE document_id = %s"), (document_id,)
                    )
                    if rows:
                        with conn.cursor() as cursor:
                            cursor.executemany(
                                sql(
                                    "INSERT INTO chunk_vectors"
                                    " (chunk_id, document_id, embedding, embedding_model)"
                                    " VALUES (%s, %s, %s::vector, %s)"
                                ),
                                rows,
                            )
            except ForeignKeyViolation as exc:  # the document or a chunk was deleted meanwhile
                raise DocumentGoneError(str(document_id)) from exc

    def delete_document(self, document_id: UUID) -> None:
        with (
            measured(self._t, kpis.VECTOR_OPS, store=STORE, op="delete"),
            self._pool.connection() as conn,
        ):
            conn.execute(sql("DELETE FROM chunk_vectors WHERE document_id = %s"), (document_id,))

    def search(self, vector: Sequence[float], document_ids: Sequence[UUID], limit: int) -> Ranked:
        literal = self._literal(vector)
        if not document_ids or limit < 1:
            return []
        with (
            measured(self._t, kpis.VECTOR_OPS, store=STORE, op="search"),
            self._pool.connection() as conn,
            conn.transaction(),
        ):
            if self._uses_iterative_scan(conn):
                conn.execute(sql("SET LOCAL hnsw.iterative_scan = strict_order"))
            rows = conn.execute(
                sql(
                    "SELECT chunk_id, 1 - (embedding <=> %s::vector) AS score"
                    " FROM chunk_vectors WHERE document_id = ANY(%s::uuid[])"
                    " ORDER BY embedding <=> %s::vector LIMIT %s"
                ),
                (literal, list(document_ids), literal, limit),
            ).fetchall()
        return [(row[0], float(row[1])) for row in rows]

    def embedding_models(self) -> set[str]:
        with self._pool.connection() as conn:
            rows = conn.execute(
                sql("SELECT DISTINCT embedding_model FROM chunk_vectors")
            ).fetchall()
        return {row[0] for row in rows}

    def _uses_iterative_scan(self, conn: Connection[Any]) -> bool:
        if self._iterative_scan is None:
            row = conn.execute(
                sql("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).fetchone()
            self._iterative_scan = row is not None and _version(row[0]) >= ITERATIVE_SCAN_SINCE
        return self._iterative_scan

    def _literal(self, vector: Sequence[float]) -> str:
        if len(vector) != self._dimension:
            raise ValueError(f"a vector must have {self._dimension} dimensions, got {len(vector)}")
        numbers = [float(x) for x in vector]
        if not all(math.isfinite(x) for x in numbers):
            raise ValueError("a vector must only hold finite numbers")
        return "[" + ",".join(repr(x) for x in numbers) + "]"


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split(".") if part.isdigit())[:2]
