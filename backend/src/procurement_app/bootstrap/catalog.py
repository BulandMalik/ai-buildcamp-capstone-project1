"""Adapts the Library's published catalog view to the qa context's `DocumentCatalog` port.

qa and library never import each other: the qa port is satisfied structurally here, where
bootstrap is allowed to know both contexts.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from procurement_app.library.application.published import ListReadyDocuments
from procurement_app.qa.application.ports import LibraryEntry


class LibraryCatalog:
    """Implements `qa.application.ports.DocumentCatalog`."""

    def __init__(self, list_ready: ListReadyDocuments) -> None:
        self._list_ready = list_ready

    def list_ready(self, document_ids: Sequence[UUID]) -> list[LibraryEntry]:
        return [
            LibraryEntry(
                document_id=d.document_id,
                title=d.title,
                revision=d.revision,
                page_count=d.page_count,
            )
            for d in self._list_ready.execute(document_ids)
        ]
