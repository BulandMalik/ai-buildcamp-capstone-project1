"""Startup check: do the stored vectors come from the configured embedding model?

Vectors from different models (or dimensions) are not comparable, so a changed
`PROCUREMENT_EMBEDDING_MODEL` makes search return noise until documents are re-indexed.
The check only logs: crashing would put the API in a restart loop that also blocks deleting
or re-uploading the affected documents.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from procurement_app.library.application.ports import Embedder, VectorIndex

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CheckEmbeddingModel:
    vectors: VectorIndex
    embedder: Embedder

    def execute(self) -> set[str]:
        """The stored models that differ from the configured one (empty when all match)."""
        configured = self.embedder.model_name
        mismatched = self.vectors.embedding_models() - {configured}
        if mismatched:
            logger.error(
                "stored vectors were made with embedding model(s) %s but the configured model "
                "is %s; search results will be unreliable until those documents are re-indexed",
                ", ".join(sorted(mismatched)),
                configured,
            )
        return mismatched
