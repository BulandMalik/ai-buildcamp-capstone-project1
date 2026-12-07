from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from procurement_app.bootstrap.http import create_http_app
from procurement_app.library.adapters.inbound.http import library_router
from procurement_app.library.adapters.outbound.local.blob_store import LocalBlobStore
from procurement_app.library.adapters.outbound.pdfium.inspector import PdfiumInspector
from procurement_app.library.application.documents import (
    DeleteDocument,
    GetDocument,
    GetDocumentFile,
    ListDocuments,
    ListElements,
    RetryDocument,
    UploadDocument,
)
from procurement_app.library.application.published import blob_key
from procurement_app.library.domain.models import (
    DocumentMetadata,
    DocumentStatus,
    Element,
    ElementKind,
    IndexingStep,
)
from procurement_app.shared import kpis
from procurement_app.shared.kernel import BBox, ContentSource, Provenance
from tests.fakes import (
    FakeDocumentRepository,
    FakeElementRepository,
    FakeJobQueue,
    RecordingTelemetry,
)
from tests.pdfs import make_encrypted_pdf, make_pdf

MAX_BYTES = 4000
MAX_PAGES = 5
PDF = make_pdf(2)
DEV_ORIGIN = "http://localhost:5173"
EVIL = "https://evil.example"


@dataclass
class Api:
    client: TestClient
    repo: FakeDocumentRepository
    queue: FakeJobQueue
    blobs: LocalBlobStore
    root: Path
    telemetry: RecordingTelemetry
    elements: FakeElementRepository

    def post(self, data: bytes, name: str = "ds.pdf", **kwargs: object) -> object:
        return self.client.post("/api/documents", files={"file": (name, data)}, **kwargs)  # type: ignore[arg-type]

    def stored_files(self) -> list[Path]:
        return [p for p in self.root.rglob("*") if p.is_file()]


@pytest.fixture
def api(tmp_path: Path) -> Api:
    repo, queue = FakeDocumentRepository(), FakeJobQueue()
    elements = FakeElementRepository(repo)
    blobs = LocalBlobStore(tmp_path / "blobs")
    telemetry = RecordingTelemetry()
    router = library_router(
        upload=UploadDocument(
            repo,
            blobs,
            queue,
            PdfiumInspector(),
            telemetry,
            max_bytes=MAX_BYTES,
            max_pages=MAX_PAGES,
        ),
        list_documents=ListDocuments(repo),
        get_document=GetDocument(repo),
        get_file=GetDocumentFile(repo, blobs),
        delete_document=DeleteDocument(repo, blobs),
        retry_document=RetryDocument(repo, queue, telemetry),
        list_elements=ListElements(repo, elements),
        max_upload_bytes=MAX_BYTES,
    )
    app = create_http_app(
        cors_origins=[DEV_ORIGIN],
        allowed_hosts=["procurement.lan"],
        routers=(router,),
        telemetry=telemetry,
    )
    client = TestClient(app, base_url="http://localhost")
    return Api(client, repo, queue, blobs, tmp_path / "blobs", telemetry, elements)


def test_upload_returns_202_and_the_document_can_be_read_back(api: Api) -> None:
    resp = api.client.post("/api/documents", files={"file": ("sit7101.pdf", PDF)})

    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "queued" and body["duplicate"] is False
    assert body["filename"] == "sit7101.pdf" and body["page_count"] == 2

    one = api.client.get(f"/api/documents/{body['id']}")
    assert one.status_code == 200 and one.json()["id"] == body["id"]
    listed = api.client.get("/api/documents").json()
    assert [d["id"] for d in listed] == [body["id"]] and listed[0]["status"] == "queued"
    assert "sha256" not in one.json()


def test_file_endpoint_returns_the_original_bytes_even_before_ingestion(api: Api) -> None:
    doc_id = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}).json()["id"]

    resp = api.client.get(f"/api/documents/{doc_id}/file")

    assert resp.status_code == 200
    assert resp.content == PDF
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["content-disposition"].startswith("inline;")


def test_duplicate_upload_returns_200_with_the_same_id(api: Api) -> None:
    first = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)})
    second = api.client.post("/api/documents", files={"file": ("renamed.pdf", PDF)})

    assert (first.status_code, second.status_code) == (202, 200)
    assert second.json()["id"] == first.json()["id"] and second.json()["duplicate"] is True
    assert len(api.repo.docs) == 1 and len(api.queue.jobs) == 1 and len(api.stored_files()) == 1


@pytest.mark.parametrize(
    ("name", "data", "message", "status"),
    [
        ("notes.txt", b"hello", "not a PDF", 400),
        ("empty.pdf", b"", "empty", 400),
        ("fake.pdf", b"%PDF-1.7 this is not really a pdf", "damaged", 400),
        ("locked.pdf", make_encrypted_pdf(), "encrypted", 400),
        ("secret.pdf", make_encrypted_pdf("pw"), "password", 400),
        ("long.pdf", make_pdf(MAX_PAGES + 1), "limit is 5", 400),
        ("huge.pdf", PDF + b"\n" * MAX_BYTES, "limit", 413),
    ],
    ids=["text", "empty", "corrupt", "owner-locked", "password", "too-many-pages", "too-big"],
)
def test_rejected_uploads_return_a_clear_error_and_store_nothing(
    api: Api, name: str, data: bytes, message: str, status: int
) -> None:
    resp = api.client.post("/api/documents", files={"file": (name, data)})

    assert resp.status_code == status
    assert message in resp.json()["detail"]
    assert api.repo.docs == {} and api.queue.jobs == [] and api.stored_files() == []
    [outcome] = api.telemetry.labels_of(kpis.UPLOADS)
    assert outcome["outcome"] == "rejected"


def test_missing_file_field_is_422(api: Api) -> None:
    assert api.client.post("/api/documents").status_code == 422


def test_hostile_filename_never_reaches_the_filesystem(api: Api) -> None:
    resp = api.client.post("/api/documents", files={"file": ("../../etc/x.pdf", PDF)})

    assert resp.json()["filename"] == "x.pdf"
    assert [p.relative_to(api.root) for p in api.stored_files()] == [
        Path(blob_key(api.repo.list()[0].id))
    ]


def test_download_header_encodes_the_display_name(api: Api) -> None:
    doc_id = api.client.post("/api/documents", files={"file": ("d\u00e4ta sheet.pdf", PDF)}).json()[
        "id"
    ]

    disposition = api.client.get(f"/api/documents/{doc_id}/file").headers["content-disposition"]

    assert disposition.startswith("inline;") and "d%C3%A4ta%20sheet.pdf" in disposition
    assert "\n" not in disposition and "\r" not in disposition


def test_upload_tid_from_the_client_header_is_stored_on_document_and_job(api: Api) -> None:
    tid = "e" * 32
    resp = api.client.post(
        "/api/documents", files={"file": ("a.pdf", PDF)}, headers={"X-App-Tid": tid}
    )

    assert resp.headers["x-app-tid"] == tid
    doc = api.repo.list()[0]
    assert doc.created_app_tid == tid and api.queue.jobs[0].app_tid == tid


def test_delete_removes_document_and_blob_then_404(api: Api) -> None:
    doc_id = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}).json()["id"]

    assert api.client.delete(f"/api/documents/{doc_id}").status_code == 204

    assert api.repo.docs == {} and api.stored_files() == []
    assert api.client.get(f"/api/documents/{doc_id}").status_code == 404
    assert api.client.delete(f"/api/documents/{doc_id}").status_code == 404


def test_unknown_id_is_404_everywhere(api: Api) -> None:
    missing = uuid4()
    for method, path in (
        ("GET", f"/api/documents/{missing}"),
        ("GET", f"/api/documents/{missing}/file"),
        ("DELETE", f"/api/documents/{missing}"),
        ("POST", f"/api/documents/{missing}/retry"),
    ):
        resp = api.client.request(method, path)
        assert resp.status_code == 404, (method, path)
        assert resp.json() == {"detail": "document not found"}


def test_malformed_id_is_422(api: Api) -> None:
    assert api.client.get("/api/documents/not-a-uuid").status_code == 422


def test_oversized_non_pdf_is_413_and_stores_nothing(api: Api) -> None:
    resp = api.client.post("/api/documents", files={"file": ("big.bin", b"x" * (3 * MAX_BYTES))})

    assert resp.status_code == 413
    assert api.repo.docs == {} and api.queue.jobs == [] and api.stored_files() == []


@pytest.mark.parametrize(
    "name",
    [
        "../../etc/x.pdf",
        "..\\..\\windows\\x.pdf",
        "/etc/passwd",
        "..",
        "a\x00b.pdf",
        "documents/../../../x.pdf",
        "x" * 600 + ".pdf",
    ],
    ids=["dotdot", "backslash", "absolute", "only-dots", "nul", "nested", "long"],
)
def test_any_filename_is_stored_at_documents_uuid_pdf(api: Api, name: str) -> None:
    resp = api.client.post("/api/documents", files={"file": (name, PDF)})

    assert resp.status_code == 202
    body = resp.json()
    shown = body["filename"]
    assert "/" not in shown and "\\" not in shown and "\x00" not in shown
    assert 0 < len(shown) <= 255
    [stored] = [p.relative_to(api.root).as_posix() for p in api.stored_files()]
    assert stored == f"documents/{UUID(body['id'])}.pdf"


def test_kpi_label_values_never_carry_ids_tids_or_filenames(api: Api) -> None:
    tid = "ab" * 16
    headers = {"X-App-Tid": tid}
    first = api.client.post(
        "/api/documents", files={"file": ("secret-name.pdf", PDF)}, headers=headers
    )
    api.client.post("/api/documents", files={"file": ("secret-name.pdf", PDF)}, headers=headers)
    api.client.post("/api/documents", files={"file": ("secret-name.pdf", b"nope")}, headers=headers)
    doc_id = first.json()["id"]
    api.client.get(f"/api/documents/{doc_id}", headers=headers)
    api.client.get(f"/api/documents/{doc_id}/file", headers=headers)
    api.client.delete(f"/api/documents/{doc_id}", headers=headers)

    forbidden = (doc_id, tid, "secret-name")
    values = [v for _, _, labels in api.telemetry.records for v in labels.values()]
    assert values and not [v for v in values if any(f in v for f in forbidden)]
    assert [lbl["outcome"] for lbl in api.telemetry.labels_of(kpis.UPLOADS)] == [
        "accepted",
        "duplicate",
        "rejected",
    ]
    routes = {lbl["route"] for lbl in api.telemetry.labels_of(kpis.HTTP_REQUESTS)}
    assert {"/documents/{document_id}", "/documents/{document_id}/file"} <= routes


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "cross-site", "Origin": EVIL},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site", "Origin": "http://localhost:3000"},
        {"Origin": EVIL},  # browser without Sec-Fetch-* headers
        {"Origin": "null"},  # sandboxed iframe or file:// page
    ],
    ids=["cross-site", "cross-site-no-origin", "other-local-port", "origin-only", "null-origin"],
)
def test_upload_started_by_another_website_is_403_and_stores_nothing(
    api: Api, headers: dict[str, str]
) -> None:
    resp = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}, headers=headers)

    assert resp.status_code == 403
    assert "other websites" in resp.json()["detail"]
    assert api.repo.docs == {} and api.queue.jobs == [] and api.stored_files() == []
    assert api.telemetry.labels_of(kpis.UPLOADS) == []


@pytest.mark.parametrize(
    "headers",
    [
        {},  # curl and scripts send neither header
        {"Sec-Fetch-Site": "same-origin", "Origin": "http://localhost:8080"},  # app behind nginx
        {"Sec-Fetch-Site": "same-origin", "Origin": DEV_ORIGIN},  # Vite dev proxy
        {"Sec-Fetch-Site": "none"},  # typed or bookmarked by the user
        {"Sec-Fetch-Site": "same-site", "Origin": DEV_ORIGIN},  # a configured CORS origin
        {"Origin": DEV_ORIGIN},
    ],
    ids=["no-headers", "nginx", "vite-proxy", "user-initiated", "cors-origin", "cors-origin-only"],
)
def test_upload_from_the_app_itself_or_without_browser_headers_is_accepted(
    api: Api, headers: dict[str, str]
) -> None:
    resp = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}, headers=headers)
    assert resp.status_code == 202


def test_cross_site_delete_is_403_but_reads_are_not_blocked(api: Api) -> None:
    doc_id = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}).json()["id"]
    cross = {"Sec-Fetch-Site": "cross-site", "Origin": EVIL}

    assert api.client.delete(f"/api/documents/{doc_id}", headers=cross).status_code == 403
    assert len(api.repo.docs) == 1 and len(api.stored_files()) == 1
    # Reads change nothing; CORS keeps their responses from the other site.
    assert api.client.get("/api/documents", headers=cross).status_code == 200


@pytest.mark.parametrize(
    ("host", "status"),
    [
        ("localhost", 200),
        ("localhost:8080", 200),
        ("127.0.0.1:8000", 200),
        ("procurement.lan", 200),  # listed in allowed_hosts
        ("evil.example", 400),  # a rebinding domain that resolves to 127.0.0.1
        ("evil.example:8080", 400),
        ("localhost.evil.example", 400),
    ],
)
def test_only_known_host_names_are_served(api: Api, host: str, status: int) -> None:
    resp = api.client.get("/api/documents", headers={"Host": host})
    assert resp.status_code == status


def test_file_missing_on_disk_is_404(api: Api) -> None:
    doc_id = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}).json()["id"]
    for path in api.stored_files():
        path.unlink()
    resp = api.client.get(f"/api/documents/{doc_id}/file")
    assert resp.status_code == 404 and "missing" in resp.json()["detail"]


# ------------------------------------------------------------------ parsed elements and metadata


def _store_elements(api: Api, doc_id: str) -> None:
    box = Provenance(1, BBox(0.1, 0.2, 0.9, 0.3))
    api.elements.replace(
        UUID(doc_id),
        [
            Element(ElementKind.HEADING, "ESD5581", (box,), section_path=("ESD5581",)),
            Element(
                ElementKind.TABLE,
                "| A |",
                (Provenance(2, BBox(0, 0, 1, 0.5)), Provenance(3, BBox(0, 0, 1, 0.5))),
                label="Table 1",
                source=ContentSource.OCR,
            ),
            Element(ElementKind.TEXT, "body", (box,)),
        ],
    )


def test_elements_are_listed_in_reading_order_with_boxes(api: Api) -> None:
    doc_id = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}).json()["id"]
    _store_elements(api, doc_id)

    body = api.client.get(f"/api/documents/{doc_id}/elements").json()

    assert [e["text"] for e in body] == ["ESD5581", "| A |", "body"]
    assert body[0]["section_path"] == ["ESD5581"] and body[0]["provenance"][0]["page"] == 1
    assert body[0]["provenance"][0]["bbox"] == [0.1, 0.2, 0.9, 0.3]
    assert (body[1]["label"], body[1]["source"]) == ("Table 1", "ocr")
    assert len({e["id"] for e in body}) == 3


def test_elements_can_be_filtered_by_page_and_kind(api: Api) -> None:
    doc_id = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}).json()["id"]
    _store_elements(api, doc_id)
    url = f"/api/documents/{doc_id}/elements"

    assert [e["text"] for e in api.client.get(url, params={"page": 3}).json()] == ["| A |"]
    assert [e["text"] for e in api.client.get(url, params={"page": 1}).json()] == [
        "ESD5581",
        "body",
    ]
    by_kind = api.client.get(url, params={"kind": "table,heading"}).json()
    assert [e["kind"] for e in by_kind] == ["heading", "table"]
    only = api.client.get(url, params={"page": 1, "kind": "text"}).json()
    assert [e["text"] for e in only] == ["body"]
    assert api.client.get(url, params={"page": 9}).json() == []


@pytest.mark.parametrize(
    "params",
    [
        {"kind": "banner"},
        {"kind": ""},
        {"kind": "text,"},
        {"page": 0},
        {"page": "x"},
        {"kind": "x" * 300},
    ],
)
def test_bad_element_filters_are_422(api: Api, params: dict[str, str | int]) -> None:
    doc_id = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}).json()["id"]
    assert api.client.get(f"/api/documents/{doc_id}/elements", params=params).status_code == 422


def test_elements_of_an_unknown_document_are_404(api: Api) -> None:
    assert api.client.get(f"/api/documents/{uuid4()}/elements").status_code == 404
    assert api.client.get("/api/documents/not-a-uuid/elements").status_code == 422


def test_metadata_and_progress_are_part_of_the_document(api: Api) -> None:
    doc_id = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}).json()["id"]
    fresh = api.client.get(f"/api/documents/{doc_id}").json()
    assert fresh["progress"] is None
    assert fresh["metadata"] == {
        "manufacturer": None,
        "part_family": None,
        "document_number": None,
        "revision": None,
        "published": None,
    }

    doc = api.repo.docs[UUID(doc_id)]
    parsing = doc.start_parsing().report_progress(3, 16)
    api.repo.save(parsing)
    assert api.client.get(f"/api/documents/{doc_id}").json()["progress"] == {
        "pages_done": 3,
        "pages_total": 16,
    }

    metadata = DocumentMetadata("onsemi", "ESD5581", "ESD5581/D", "Rev. 6", "August 2018")
    api.repo.save(parsing.start_indexing(2, metadata).mark_ready())
    ready = api.client.get(f"/api/documents/{doc_id}").json()
    assert ready["progress"] is None and ready["metadata"]["revision"] == "Rev. 6"
    assert api.client.get("/api/documents").json()[0]["metadata"]["part_family"] == "ESD5581"


def _fail(api: Api, doc_id: str, step: IndexingStep | None) -> None:
    doc = api.repo.docs[UUID(doc_id)].start_parsing()
    if step is not None:
        doc = doc.start_indexing(2).report_step(step)
    api.repo.save(doc.mark_failed("processing failed because of an internal error"))


def test_a_document_reports_its_stage_and_where_it_failed(api: Api) -> None:
    doc_id = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}).json()["id"]
    body = api.client.get(f"/api/documents/{doc_id}").json()
    assert (body["stage"], body["failed_stage"]) == ("queued", None)

    indexing = api.repo.docs[UUID(doc_id)].start_parsing().start_indexing(2)
    api.repo.save(indexing.report_step(IndexingStep.EMBEDDING))
    listed = api.client.get("/api/documents").json()[0]
    assert (listed["status"], listed["stage"]) == ("indexing", "embedding")

    _fail_from(api, doc_id)
    failed = api.client.get(f"/api/documents/{doc_id}").json()
    assert (failed["status"], failed["stage"], failed["failed_stage"]) == (
        "failed",
        "failed",
        "embedding",
    )


def _fail_from(api: Api, doc_id: str) -> None:
    api.repo.save(api.repo.docs[UUID(doc_id)].mark_failed("processing failed"))


def test_retry_requeues_a_failed_document_with_a_new_job_for_the_request_tid(api: Api) -> None:
    tid = "d" * 32
    doc_id = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}).json()["id"]
    _fail(api, doc_id, IndexingStep.EMBEDDING)
    assert api.client.get(f"/api/documents/{doc_id}").json()["failed_stage"] == "embedding"

    resp = api.client.post(f"/api/documents/{doc_id}/retry", headers={"X-App-Tid": tid})

    assert resp.status_code == 202
    body = resp.json()
    assert (body["status"], body["error"], body["failed_stage"]) == ("queued", None, None)
    assert len(api.queue.jobs) == 2
    assert api.queue.jobs[-1].document_id == UUID(doc_id) and api.queue.jobs[-1].app_tid == tid
    assert api.repo.docs[UUID(doc_id)].status is DocumentStatus.QUEUED
    assert api.telemetry.labels_of(kpis.RETRIES) == [{"outcome": "accepted"}]


def test_retry_of_a_document_that_has_not_failed_is_409(api: Api) -> None:
    doc_id = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}).json()["id"]

    resp = api.client.post(f"/api/documents/{doc_id}/retry")

    assert resp.status_code == 409 and "failed" in resp.json()["detail"]
    assert len(api.queue.jobs) == 1


def test_retry_when_the_queue_is_down_keeps_the_document_failed(api: Api) -> None:
    doc_id = api.client.post("/api/documents", files={"file": ("a.pdf", PDF)}).json()["id"]
    _fail(api, doc_id, None)

    def broken(document_id: UUID, app_tid: str) -> None:
        raise ConnectionError("queue down")

    api.queue.enqueue = broken  # type: ignore[method-assign]
    client = TestClient(api.client.app, base_url="http://localhost", raise_server_exceptions=False)

    assert client.post(f"/api/documents/{doc_id}/retry").status_code == 500
    assert api.repo.docs[UUID(doc_id)].status is DocumentStatus.FAILED
