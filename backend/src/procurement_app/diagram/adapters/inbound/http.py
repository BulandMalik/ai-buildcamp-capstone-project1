"""HTTP route of the diagram context: `POST /api/documents/{id}/regions/ask`.

Only calls the `AskAboutRegion` use case. Status codes: 422 invalid region, question or page;
404 unknown document; 409 document not ready; 503 vision provider failure (safe message).
The response carries the exact crop the model saw, so the UI can show it next to the answer.
"""

from __future__ import annotations

import base64
import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from procurement_app.diagram.application.ask_region import AskAboutRegion
from procurement_app.diagram.application.ports import VisionModelError
from procurement_app.diagram.domain.models import (
    MAX_QUESTION_CHARS,
    MIN_REGION_AREA,
    RegionQuestion,
)
from procurement_app.shared.kernel import (
    BBox,
    DocumentNotFoundError,
    DocumentNotReadyError,
    PageOutOfRangeError,
)

logger = logging.getLogger(__name__)

UNAVAILABLE_MESSAGE = (
    "The vision model could not answer right now. The model provider may be unavailable or "
    "rate limited; try again in a moment."
)


class RegionAskIn(BaseModel):
    page: int = Field(ge=1)
    bbox: Annotated[list[float], Field(min_length=4, max_length=4)]
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)

    @field_validator("bbox")
    @classmethod
    def _valid_box(cls, value: list[float]) -> list[float]:
        box = BBox(*value)  # InvalidBBoxError is a ValueError: outside [0, 1] or no area
        if box.area < MIN_REGION_AREA:
            raise ValueError("selected region is too small")
        return value

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("question must not be blank")
        return value

    def to_question(self, document_id: UUID) -> RegionQuestion:
        return RegionQuestion(document_id, self.page, BBox(*self.bbox), self.question)


def diagram_router(ask_region: AskAboutRegion) -> APIRouter:
    router = APIRouter(prefix="/documents", tags=["diagram"])

    @router.post("/{document_id}/regions/ask")
    def ask(document_id: UUID, body: RegionAskIn) -> dict[str, Any]:
        try:
            result = ask_region.execute(body.to_question(document_id))
        except DocumentNotFoundError as exc:
            raise HTTPException(status_code=404, detail="document not found") from exc
        except DocumentNotReadyError as exc:
            raise HTTPException(status_code=409, detail="document is not ready yet") from exc
        except PageOutOfRangeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except VisionModelError as exc:
            logger.error("vision model failed: %s", exc)  # the message is key-safe by contract
            raise HTTPException(status_code=503, detail=UNAVAILABLE_MESSAGE) from None
        return {
            "document_id": str(document_id),
            "page": body.page,
            "bbox": body.bbox,
            "answer": result.text,
            "crop_png_base64": base64.b64encode(result.crop_png).decode("ascii"),
            "region_text": result.region_text,
            "source": "vision_model",
        }

    return router
