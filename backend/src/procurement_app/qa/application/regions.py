"""The selected region as an assistant source. Shared by the agent and the workflow engine.

The vision model's reading of the region becomes one `Passage` at the selected page and box,
tagged `VISION_MODEL`, so the citation gate treats it like any other source and the UI
presents it as approximate and highlights the box.
"""

from __future__ import annotations

from procurement_app.qa.application.ports import SelectedRegion
from procurement_app.shared.kernel import (
    ContentSource,
    DocumentNotFoundError,
    DocumentNotReadyError,
    PageOutOfRangeError,
    Passage,
    Provenance,
)

REGION_SECTION = "Selected region"

# Expected, user-fixable outcomes. Provider failures (VisionModelError) are not caught
# on purpose: they surface as the `error` event of the chat stream.
REGION_UNAVAILABLE = (DocumentNotFoundError, DocumentNotReadyError, PageOutOfRangeError)


def region_passage(region: SelectedRegion, text: str) -> Passage:
    return Passage(
        document_id=region.document_id,
        text=text,
        provenance=(Provenance(page=region.page, bbox=region.bbox),),
        section_path=(REGION_SECTION,),
        score=1.0,
        source=ContentSource.VISION_MODEL,
    )


def region_unavailable_note(error: Exception) -> str:
    """What the model is told when the region cannot be read; no ids, paths or traces."""
    if isinstance(error, PageOutOfRangeError):
        reason = "the selected page does not exist in that document"
    elif isinstance(error, DocumentNotReadyError):
        reason = "the document is not ready yet"
    else:
        reason = "the document is no longer available"
    return f"The selected region could not be read: {reason}. Answer from search results only."
