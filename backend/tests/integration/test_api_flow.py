"""The real app (lifespan, migrations, Postgres adapters, local blobs) end to end over HTTP."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from procurement_app.bootstrap.container import Container, build_container
from procurement_app.bootstrap.main import create_app
from procurement_app.bootstrap.settings import Settings
from tests.integration.conftest import MIGRATIONS
from tests.pdfs import make_encrypted_pdf, make_pdf

pytestmark = pytest.mark.integration


@pytest.fixture
def container(database_url: str, make_schema: Callable[[], str], tmp_path: Path) -> Container:
    schema = make_schema()
    separator = "&" if "?" in database_url else "?"
    scoped_url = f"{database_url}{separator}options={quote(f'-c search_path={schema}')}"
    return build_container(
        Settings(
            database_url=scoped_url,
            blob_dir=tmp_path / "blobs",
            migrations_dir=MIGRATIONS,
            max_pages=10,
        )
    )


@pytest.fixture
def client(container: Container) -> Iterator[TestClient]:
    with TestClient(
        create_app(container), base_url="http://localhost"
    ) as c:  # runs the lifespan: migrate, open the pool
        yield c


def test_upload_worker_list_file_delete(client: TestClient, container: Container) -> None:
    pdf = make_pdf(4)
    tid = "a1" * 16

    upload = client.post(
        "/api/documents", files={"file": ("sit7101.pdf", pdf)}, headers={"X-App-Tid": tid}
    )
    assert upload.status_code == 202
    doc_id = upload.json()["id"]
    assert client.get(f"/api/documents/{doc_id}").json()["status"] == "queued"

    # The worker is a separate process in production; here we call its use case directly.
    assert container.library.process_next_job.run_once() is True

    body = client.get(f"/api/documents/{doc_id}").json()
    assert body["status"] == "ready" and body["page_count"] == 4 and body["error"] is None
    assert [d["id"] for d in client.get("/api/documents").json()] == [doc_id]
    assert client.get(f"/api/documents/{doc_id}/file").content == pdf

    with container.library.pool.connection() as conn:
        assert conn.execute("SELECT app_tid, status FROM jobs").fetchall() == [(tid, "done")]
        assert conn.execute("SELECT created_app_tid FROM documents").fetchall() == [(tid,)]

    assert client.delete(f"/api/documents/{doc_id}").status_code == 204
    assert client.get(f"/api/documents/{doc_id}").status_code == 404
    with container.library.pool.connection() as conn:
        assert conn.execute("SELECT count(*) FROM jobs").fetchone() == (0,)
    assert not list((container.settings.blob_dir).rglob("*.pdf"))


def test_duplicates_and_rejections_leave_one_row_and_no_extra_blobs(
    client: TestClient, container: Container
) -> None:
    pdf = make_pdf(1)
    first = client.post("/api/documents", files={"file": ("a.pdf", pdf)})
    again = client.post("/api/documents", files={"file": ("b.pdf", pdf)})
    assert (first.status_code, again.status_code) == (202, 200)
    assert again.json()["id"] == first.json()["id"]

    bad = {
        "text.pdf": b"hello",
        "locked.pdf": make_encrypted_pdf(),
        "long.pdf": make_pdf(11),
    }
    for name, data in bad.items():
        assert client.post("/api/documents", files={"file": (name, data)}).status_code == 400

    with container.library.pool.connection() as conn:
        assert conn.execute("SELECT count(*) FROM documents").fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM jobs").fetchone() == (1,)
    assert len(list(container.settings.blob_dir.rglob("*.pdf"))) == 1


def test_a_second_startup_applies_no_migrations_and_keeps_data(
    client: TestClient, container: Container
) -> None:
    doc_id = client.post("/api/documents", files={"file": ("a.pdf", make_pdf(1))}).json()["id"]

    # Same database, new process: `create_app` again runs the migrations again.
    with TestClient(
        create_app(build_container(container.settings)), base_url="http://localhost"
    ) as second:
        assert [d["id"] for d in second.get("/api/documents").json()] == [doc_id]

    with container.library.pool.connection() as conn:
        rows = conn.execute("SELECT filename FROM schema_migrations").fetchall()
    assert rows == [("0001_documents_jobs.sql",)]
