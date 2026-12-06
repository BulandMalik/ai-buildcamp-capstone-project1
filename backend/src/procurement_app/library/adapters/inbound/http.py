"""HTTP routes of the Library context: `/api/documents`. Only calls use cases."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from procurement_app.library.application.documents import (
    DeleteDocument,
    DocumentNotRetryableError,
    GetDocument,
    GetDocumentFile,
    ListDocuments,
    ListElements,
    RetryDocument,
    UploadDocument,
)
from procurement_app.library.application.published import DocumentNotFoundError
from procurement_app.library.domain.models import Document, ElementKind, StoredElement
from procurement_app.library.domain.upload import FileTooLargeError, UploadRejectedError


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="document not found")


class MetadataOut(BaseModel):
    manufacturer: str | None
    part_family: str | None
    document_number: str | None
    revision: str | None
    published: str | None


class ProgressOut(BaseModel):
    pages_done: int
    pages_total: int


class DocumentOut(BaseModel):
    id: UUID
    filename: str
    status: str
    stage: str  # finest-grained: queued | parsing | chunking | embedding | storing | ready | failed
    failed_stage: str | None  # the stage a failed document stopped in
    page_count: int | None
    error: str | None
    created_at: datetime
    metadata: MetadataOut
    progress: ProgressOut | None

    @classmethod
    def of(cls, document: Document) -> DocumentOut:
        m = document.metadata
        return cls(
            id=document.id,
            filename=document.filename,
            status=document.status.value,
            stage=document.stage,
            failed_stage=document.failed_stage,
            page_count=document.page_count,
            error=document.error,
            created_at=document.created_at,
            metadata=MetadataOut(
                manufacturer=m.manufacturer,
                part_family=m.part_family,
                document_number=m.document_number,
                revision=m.revision,
                published=m.published,
            ),
            progress=(
                ProgressOut(
                    pages_done=document.progress.pages_done,
                    pages_total=document.progress.pages_total,
                )
                if document.progress
                else None
            ),
        )


class BoxOut(BaseModel):
    page: int
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1 in [0, 1], top-left origin


class ElementOut(BaseModel):
    id: UUID
    kind: str
    label: str | None
    text: str
    source: str
    section_path: list[str]
    provenance: list[BoxOut]

    @classmethod
    def of(cls, stored: StoredElement) -> ElementOut:
        e = stored.element
        return cls(
            id=stored.id,
            kind=e.kind.value,
            label=e.label,
            text=e.text,
            source=e.source.value,
            section_path=list(e.section_path),
            provenance=[
                BoxOut(page=p.page, bbox=(p.bbox.x0, p.bbox.y0, p.bbox.x1, p.bbox.y1))
                for p in e.provenance
            ],
        )


def _parse_kinds(raw: str) -> frozenset[ElementKind]:
    """`figure,table` -> kinds; raises HTTP 422 for an empty list or an unknown kind."""
    names = [n.strip() for n in raw.split(",")]
    try:
        kinds = frozenset(ElementKind(n) for n in names)
    except ValueError as exc:
        allowed = ", ".join(k.value for k in ElementKind)
        raise HTTPException(status_code=422, detail=f"kind must be one of: {allowed}") from exc
    return kinds


class UploadOut(DocumentOut):
    duplicate: bool


def library_router(
    *,
    upload: UploadDocument,
    list_documents: ListDocuments,
    get_document: GetDocument,
    get_file: GetDocumentFile,
    delete_document: DeleteDocument,
    retry_document: RetryDocument,
    list_elements: ListElements,
    max_upload_bytes: int,
) -> APIRouter:
    router = APIRouter(prefix="/documents", tags=["documents"])

    @router.post("", status_code=202)
    def upload_document(file: Annotated[UploadFile, File()], response: Response) -> UploadOut:
        # Read one byte more than allowed: enough to see that the limit was crossed
        # without holding an arbitrarily large body in memory.
        data = file.file.read(max_upload_bytes + 1)
        try:
            result = upload.execute(file.filename, data)
        except FileTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except UploadRejectedError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if result.duplicate:
            response.status_code = 200  # an existing document, nothing new was accepted
        return UploadOut(**DocumentOut.of(result.document).model_dump(), duplicate=result.duplicate)

    @router.get("")
    def list_all() -> list[DocumentOut]:
        return [DocumentOut.of(d) for d in list_documents.execute()]

    @router.get("/{document_id}")
    def get_one(document_id: UUID) -> DocumentOut:
        try:
            return DocumentOut.of(get_document.execute(document_id))
        except DocumentNotFoundError as exc:
            raise _not_found() from exc

    @router.get("/{document_id}/elements")
    def elements(
        document_id: UUID,
        page: Annotated[int | None, Query(ge=1)] = None,
        kind: Annotated[str | None, Query(max_length=200)] = None,
    ) -> list[ElementOut]:
        kinds = _parse_kinds(kind) if kind is not None else None
        try:
            found = list_elements.execute(document_id, page, kinds)
        except DocumentNotFoundError as exc:
            raise _not_found() from exc
        return [ElementOut.of(s) for s in found]

    @router.get("/{document_id}/file")
    def download(document_id: UUID) -> FileResponse:
        try:
            stored = get_file.execute(document_id)
        except DocumentNotFoundError as exc:
            raise _not_found() from exc
        if not stored.path.is_file():
            raise HTTPException(status_code=404, detail="the stored file is missing")
        return FileResponse(
            stored.path,
            media_type="application/pdf",
            filename=stored.filename,
            content_disposition_type="inline",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @router.post("/{document_id}/retry", status_code=202)
    def retry(document_id: UUID) -> DocumentOut:
        try:
            return DocumentOut.of(retry_document.execute(document_id))
        except DocumentNotFoundError as exc:
            raise _not_found() from exc
        except DocumentNotRetryableError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.delete("/{document_id}", status_code=204)
    def remove(document_id: UUID) -> Response:
        try:
            delete_document.execute(document_id)
        except DocumentNotFoundError as exc:
            raise _not_found() from exc
        return Response(status_code=204)

    return router
