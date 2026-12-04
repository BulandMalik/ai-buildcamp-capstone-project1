"""HTTP routes of the Library context: `/api/documents`. Only calls use cases."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from procurement_app.library.application.documents import (
    DeleteDocument,
    GetDocument,
    GetDocumentFile,
    ListDocuments,
    UploadDocument,
)
from procurement_app.library.application.published import DocumentNotFoundError
from procurement_app.library.domain.models import Document
from procurement_app.library.domain.upload import FileTooLargeError, UploadRejectedError


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="document not found")


class DocumentOut(BaseModel):
    id: UUID
    filename: str
    status: str
    page_count: int | None
    error: str | None
    created_at: datetime

    @classmethod
    def of(cls, document: Document) -> DocumentOut:
        return cls(
            id=document.id,
            filename=document.filename,
            status=document.status.value,
            page_count=document.page_count,
            error=document.error,
            created_at=document.created_at,
        )


class UploadOut(DocumentOut):
    duplicate: bool


def library_router(
    *,
    upload: UploadDocument,
    list_documents: ListDocuments,
    get_document: GetDocument,
    get_file: GetDocumentFile,
    delete_document: DeleteDocument,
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

    @router.delete("/{document_id}", status_code=204)
    def remove(document_id: UUID) -> Response:
        try:
            delete_document.execute(document_id)
        except DocumentNotFoundError as exc:
            raise _not_found() from exc
        return Response(status_code=204)

    return router
