"""Hybrid retrieval rules (pure). Works with any vector store and keyword index."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

RRF_K = 60  # standard constant from the RRF paper; dampens the weight of top ranks


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[UUID]], limit: int, k: int = RRF_K
) -> list[tuple[UUID, float]]:
    """Merge ranked id lists (best first) into one ranking.

    score(id) = sum over lists of 1 / (k + rank), rank starting at 1. Uses only ranks,
    so scores from different engines (cosine, BM25) never need to be comparable.
    Ties keep the order in which ids were first seen.
    """
    if limit < 1:
        return []
    scores: dict[UUID, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    ordered = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    return ordered[:limit]
