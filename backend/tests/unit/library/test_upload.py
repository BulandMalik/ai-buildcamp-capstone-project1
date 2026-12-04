from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from procurement_app.library.application.documents import (
    DeleteDocument,
    GetDocument,
    GetDocumentFile,
    ListDocuments,
    UploadDocument,
)
from procurement_app.library.application.ports import DuplicateDocumentError, PdfInfo
from procurement_app.library.application.published import DocumentNotFoundError, blob_key
from procurement_app.library.domain.models import Document, DocumentStatus
from procurement_app.library.domain.upload import (
    CorruptPdfError,
    FileTooLargeError,
    NotAPdfError,
    UploadRejectedError,
)
from procurement_app.shared import kpis
from procurement_app.shared.telemetry import bind_app_tid
from tests.fakes import (
    FakeBlobStore,
    FakeDocumentRepository,
    FakeJobQueue,
    FakePdfInspector,
    RecordingTelemetry,
)

PDF = b"%PDF-1.7\n% fake datasheet\n"
TID = "c" * 32
MAX_BYTES = 1024
MAX_PAGES = 10


@dataclass
class Env:
    repo: FakeDocumentRepository
    blobs: FakeBlobStore
    queue: FakeJobQueue
    inspector: FakePdfInspector
    telemetry: RecordingTelemetry
    upload: UploadDocument


def build(
    tmp_path: Path,
    *,
    repo: FakeDocumentRepository | None = None,
    queue: FakeJobQueue | None = None,
    blobs: FakeBlobStore | None = None,
) -> Env:
    repo = repo or FakeDocumentRepository()
    queue = queue or FakeJobQueue()
    blobs = blobs or FakeBlobStore(root=tmp_path)
    inspector = FakePdfInspector(info=PdfInfo(page_count=4))
    telemetry = RecordingTelemetry()
    upload = UploadDocument(
        repo, blobs, queue, inspector, telemetry, max_bytes=MAX_BYTES, max_pages=MAX_PAGES
    )
    return Env(repo, blobs, queue, inspector, telemetry, upload)


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return build(tmp_path)


def outcomes(env: Env) -> list[dict[str, str]]:
    return env.telemetry.labels_of(kpis.UPLOADS)


def assert_nothing_stored(env: Env) -> None:
    assert env.repo.docs == {} and env.queue.jobs == [] and env.blobs.blobs == {}


# ------------------------------------------------------------------ accepted


def test_valid_upload_registers_blob_document_and_job(env: Env) -> None:
    with bind_app_tid(TID):
        result = env.upload.execute("sit7101.pdf", PDF)

    doc = result.document
    assert not result.duplicate
    assert doc.status is DocumentStatus.QUEUED
    assert doc.page_count == 4 and doc.sha256 == hashlib.sha256(PDF).hexdigest()
    assert env.repo.get(doc.id) == doc
    assert env.blobs.blobs == {blob_key(doc.id): PDF}
    [job] = env.queue.of(doc.id)
    assert job.status == "queued"
    assert job.app_tid == doc.created_app_tid == TID
    assert outcomes(env) == [{"outcome": "accepted"}]


def test_upload_without_bound_tid_still_records_a_valid_one(env: Env) -> None:
    doc = env.upload.execute("a.pdf", PDF).document
    assert doc.created_app_tid is not None and len(doc.created_app_tid) == 32
    assert env.queue.of(doc.id)[0].app_tid == doc.created_app_tid


def test_hostile_filename_is_only_a_display_name(env: Env) -> None:
    doc = env.upload.execute("../../etc/x.pdf", PDF).document
    assert doc.filename == "x.pdf"
    assert list(env.blobs.blobs) == [f"documents/{doc.id}.pdf"]


def test_missing_filename_gets_a_default(env: Env) -> None:
    assert env.upload.execute(None, PDF).document.filename == "upload.pdf"


# ------------------------------------------------------------------ duplicates


def test_same_bytes_twice_return_the_same_document(env: Env) -> None:
    first = env.upload.execute("a.pdf", PDF)
    second = env.upload.execute("other-name.pdf", PDF)

    assert second.duplicate and second.document.id == first.document.id
    assert second.document.filename == "a.pdf"
    assert len(env.repo.docs) == 1 and len(env.queue.jobs) == 1 and len(env.blobs.blobs) == 1
    assert [o["outcome"] for o in outcomes(env)] == ["accepted", "duplicate"]


def test_duplicate_of_a_failed_document_is_returned_unchanged(env: Env) -> None:
    first = env.upload.execute("a.pdf", PDF).document
    failed = first.start_parsing().mark_failed("boom")
    env.repo.save(failed)

    again = env.upload.execute("a.pdf", PDF)

    assert again.duplicate and again.document == failed
    assert len(env.queue.jobs) == 1


class RacingRepo(FakeDocumentRepository):
    """Hides the winner from the first lookup, like a concurrent upload committing between
    our duplicate check and our insert."""

    def __init__(self) -> None:
        super().__init__()
        self.lookups = 0

    def find_by_sha256(self, sha256: str) -> Document | None:
        self.lookups += 1
        return None if self.lookups == 1 else super().find_by_sha256(sha256)


def test_concurrent_identical_upload_falls_back_to_the_existing_document(tmp_path: Path) -> None:
    repo = RacingRepo()
    env = build(tmp_path, repo=repo)
    winner = Document.register(uuid4(), "w.pdf", hashlib.sha256(PDF).hexdigest(), datetime.now(UTC))
    repo.save(winner)

    result = env.upload.execute("loser.pdf", PDF)

    assert result.duplicate and result.document.id == winner.id
    assert env.blobs.blobs == {}  # the loser's blob was removed
    assert env.queue.jobs == [] and len(repo.docs) == 1
    assert outcomes(env) == [{"outcome": "duplicate"}]


def test_duplicate_error_without_a_winner_is_raised(tmp_path: Path) -> None:
    class Vanishing(FakeDocumentRepository):
        def find_by_sha256(self, sha256: str) -> Document | None:
            return None

        def save(self, document: Document) -> None:
            raise DuplicateDocumentError(document.sha256)

    env = build(tmp_path, repo=Vanishing())
    with pytest.raises(DuplicateDocumentError):
        env.upload.execute("a.pdf", PDF)
    assert env.blobs.blobs == {}
    assert outcomes(env) == [{"outcome": "failure", "error_type": "DuplicateDocumentError"}]


# ------------------------------------------------------------------ rejections


@pytest.mark.parametrize(
    ("data", "error"),
    [
        (b"", NotAPdfError),
        (b"just text", NotAPdfError),
        (PDF + b"x" * MAX_BYTES, FileTooLargeError),
    ],
)
def test_bad_bytes_are_rejected_and_nothing_is_stored(
    env: Env, data: bytes, error: type[UploadRejectedError]
) -> None:
    with pytest.raises(error):
        env.upload.execute("a.pdf", data)
    assert_nothing_stored(env)
    assert outcomes(env) == [{"outcome": "rejected", "error_type": error.__name__}]
    assert env.inspector.calls == 0  # cheap checks run before pdfium sees the bytes


@pytest.mark.parametrize(
    ("info", "error", "match"),
    [
        (PdfInfo(page_count=3, encrypted=True), "EncryptedPdfError", "encrypted"),
        (PdfInfo(page_count=MAX_PAGES + 1), "TooManyPagesError", "limit is 10"),
    ],
)
def test_inspected_files_are_rejected(env: Env, info: PdfInfo, error: str, match: str) -> None:
    env.inspector.info = info
    with pytest.raises(UploadRejectedError, match=match) as raised:
        env.upload.execute("a.pdf", PDF)
    assert type(raised.value).__name__ == error
    assert_nothing_stored(env)
    assert outcomes(env) == [{"outcome": "rejected", "error_type": error}]


def test_page_limit_is_inclusive(env: Env) -> None:
    env.inspector.info = PdfInfo(page_count=MAX_PAGES)
    assert env.upload.execute("a.pdf", PDF).document.page_count == MAX_PAGES


def test_corrupt_pdf_from_the_inspector_is_rejected(env: Env) -> None:
    env.inspector.error = CorruptPdfError("the PDF could not be read")
    with pytest.raises(CorruptPdfError):
        env.upload.execute("a.pdf", PDF)
    assert_nothing_stored(env)
    assert outcomes(env) == [{"outcome": "rejected", "error_type": "CorruptPdfError"}]


def test_unexpected_inspector_error_is_counted_as_failure(env: Env) -> None:
    env.inspector.error = RuntimeError("pdfium crashed")
    with pytest.raises(RuntimeError):
        env.upload.execute("a.pdf", PDF)
    assert_nothing_stored(env)
    assert outcomes(env) == [{"outcome": "failure", "error_type": "RuntimeError"}]


# ------------------------------------------------------------------ cleanup


def test_enqueue_failure_removes_row_and_blob(tmp_path: Path) -> None:
    class BrokenQueue(FakeJobQueue):
        def enqueue(self, document_id: UUID, app_tid: str) -> None:
            raise ConnectionError("db down")

    env = build(tmp_path, queue=BrokenQueue())
    with pytest.raises(ConnectionError):
        env.upload.execute("a.pdf", PDF)
    assert_nothing_stored(env)
    assert outcomes(env) == [{"outcome": "failure", "error_type": "ConnectionError"}]


def test_save_failure_removes_the_blob(tmp_path: Path) -> None:
    class BrokenRepo(FakeDocumentRepository):
        def save(self, document: Document) -> None:
            raise ConnectionError("db down")

    env = build(tmp_path, repo=BrokenRepo())
    with pytest.raises(ConnectionError):
        env.upload.execute("a.pdf", PDF)
    assert_nothing_stored(env)


def test_cleanup_failure_is_logged_not_raised(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    class StuckBlobs(FakeBlobStore):
        def delete(self, key: str) -> None:
            raise OSError("read-only filesystem")

    class BrokenRepo(FakeDocumentRepository):
        def save(self, document: Document) -> None:
            raise ConnectionError("db down")

    env = build(tmp_path, repo=BrokenRepo(), blobs=StuckBlobs(root=tmp_path))
    with pytest.raises(ConnectionError):  # the original error, not the cleanup error
        env.upload.execute("a.pdf", PDF)
    assert "could not remove blob" in caplog.text


# ------------------------------------------------------------------ list / get / file / delete


def test_list_get_and_file(env: Env) -> None:
    a = env.upload.execute("a.pdf", PDF).document
    b = env.upload.execute("b.pdf", PDF + b"2").document

    assert [d.id for d in ListDocuments(env.repo).execute()] == [a.id, b.id]
    assert GetDocument(env.repo).execute(a.id) == a
    stored = GetDocumentFile(env.repo, env.blobs).execute(b.id)
    assert stored.filename == "b.pdf"
    assert stored.path == env.blobs.path(blob_key(b.id))


def test_file_is_served_for_documents_that_are_not_ready(env: Env) -> None:
    doc = env.upload.execute("a.pdf", PDF).document
    assert doc.status is DocumentStatus.QUEUED
    assert GetDocumentFile(env.repo, env.blobs).execute(doc.id).filename == "a.pdf"


def test_unknown_ids_raise_not_found(env: Env) -> None:
    missing = uuid4()
    for call in (
        lambda: GetDocument(env.repo).execute(missing),
        lambda: GetDocumentFile(env.repo, env.blobs).execute(missing),
        lambda: DeleteDocument(env.repo, env.blobs).execute(missing),
    ):
        with pytest.raises(DocumentNotFoundError):
            call()


def test_delete_removes_row_and_blob(env: Env) -> None:
    doc = env.upload.execute("a.pdf", PDF).document
    DeleteDocument(env.repo, env.blobs).execute(doc.id)
    assert env.repo.get(doc.id) is None and env.blobs.blobs == {}


def test_delete_survives_a_blob_error(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    class StuckBlobs(FakeBlobStore):
        def delete(self, key: str) -> None:
            raise OSError("busy")

    env = build(tmp_path, blobs=StuckBlobs(root=tmp_path))
    doc = env.upload.execute("a.pdf", PDF).document
    DeleteDocument(env.repo, env.blobs).execute(doc.id)
    assert env.repo.get(doc.id) is None
    assert "blob could not be removed" in caplog.text
