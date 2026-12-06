"""KeywordIndex on Postgres full text (`chunks.tsv`, db/migrations/0003).

The `simple` configuration keeps part numbers, units and symbols as written (no stemming,
no English stopwords), so "SiT7101", "µA" and "Ω" are found exactly. `tsv` is a generated
column of `chunks`, so indexing and deleting need no work here: writing or deleting the
chunks (PgChunkRepository) is what indexes and un-indexes them.

A question is not a phrase: `plainto_tsquery` would AND "what", "is" and "the" and find
nothing in a terse table row. Instead the query's lexemes are OR-ed (minus a few common
question words, when something else is left) and ranked with `ts_rank_cd`, so chunks that
match more of the terms score higher.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg_pool import ConnectionPool

from procurement_app.library.adapters.outbound.postgres.sql import sql
from procurement_app.library.application.ports import Ranked
from procurement_app.library.domain.models import Chunk

QUESTION_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from",
        "has", "have", "how", "in", "is", "it", "of", "on", "or", "should", "that", "the",
        "there", "this", "to", "was", "were", "what", "when", "where", "which", "who", "with",
    }
)  # fmt: skip
MAX_QUERY_LEXEMES = 32


def query_lexemes(lexemes: Sequence[str]) -> list[str]:
    """The lexemes to search for: question words dropped when others remain, no repeats, and
    none with a quote or backslash (they cannot be written safely into a tsquery)."""
    clean = [x for x in dict.fromkeys(lexemes) if x and "'" not in x and "\\" not in x]
    meaningful = [x for x in clean if x not in QUESTION_STOPWORDS]
    return (meaningful or clean)[:MAX_QUERY_LEXEMES]


def tsquery_text(lexemes: Sequence[str]) -> str:
    """`'a' | 'b'`: every lexeme quoted, so operators and punctuation in it are literal."""
    return " | ".join(f"'{x}'" for x in lexemes)


class PgKeywordIndex:
    def __init__(self, pool: ConnectionPool[Connection[Any]]) -> None:
        self._pool = pool

    def index(self, document_id: UUID, chunks: Sequence[Chunk]) -> None:
        """Nothing to do: `chunks.tsv` is generated when the chunks are written."""

    def delete_document(self, document_id: UUID) -> None:
        """Nothing to do: the tokens go with the chunk rows."""

    def search(self, text: str, document_ids: Sequence[UUID], limit: int) -> Ranked:
        if not text.strip() or not document_ids or limit < 1:
            return []
        with self._pool.connection() as conn:
            lexemes = query_lexemes(
                [
                    row[0]
                    for row in conn.execute(
                        sql("SELECT lexeme FROM unnest(to_tsvector('simple', %s))"), (text,)
                    ).fetchall()
                ]
            )
            if not lexemes:  # punctuation only
                return []
            rows = conn.execute(
                sql(
                    "SELECT c.id, ts_rank_cd(c.tsv, q.query) AS score"
                    " FROM chunks c, (SELECT to_tsquery('simple', %s) AS query) q"
                    " WHERE c.document_id = ANY(%s::uuid[]) AND c.tsv @@ q.query"
                    " ORDER BY score DESC, c.document_id, c.ordinal LIMIT %s"
                ),
                (tsquery_text(lexemes), list(document_ids), limit),
            ).fetchall()
        return [(row[0], float(row[1])) for row in rows]
