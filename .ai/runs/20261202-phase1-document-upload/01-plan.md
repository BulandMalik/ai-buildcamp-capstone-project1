# Plan: Phase 1 – PDF upload, document registry, blob storage, job queue, worker skeleton

- Run ID: 20261202-phase1-document-upload
- Branch: feat/phase1-document-upload
- Status: APPROVED (by bulandmalik, 2026-12-02) with the default answers to open questions 1–7

## Goal
Users can upload, list, fetch, and delete datasheet PDFs. Each upload is validated, deduplicated by SHA-256, stored as a blob, registered as a `queued` `Document` with a Postgres job, and a worker claims the job and moves the document to `ready`. The upload's `app_tid` is carried end to end.

## Non-goals
- Parsing, OCR, chunking, embedding, indexing (phases 2–3). Embedding dimension is not relevant here.
- Retry/re-index endpoint, `stage_progress` updates, `/api/ready`, auth, frontend UI (phase 5).
- Publishing `ListDocuments` to qa (phase 4). Alembic, domain events, new contexts.

## Open questions (defaults assumed below; answers 1 and 6 change the design)
1. **Atomic insert.** Architecture 5.1 wants the `documents` row and the `jobs` row in one transaction, but `DocumentRepository` and `JobQueue` are separate ports. Default: two calls (blob, then document, then job). If enqueue fails, delete the row and the blob. Alternative: one Pg adapter method that writes both rows in one transaction.
2. **Duplicate upload status code.** Default: `200` with the existing id and `"duplicate": true`. A new upload gets `202`.
3. **Duplicate of a `failed` document.** Default: return it unchanged. Retry comes in a later phase.
4. **What counts as "encrypted".** Default: reject any PDF that has a security handler, including owner-password-only files that would still open.
5. **`GET /{id}/file` for documents that are not ready.** Default: serve the file for any existing document, because the viewer may show it during ingestion. The published `DocumentFiles` stays ready-only.
6. **Who runs migrations.** Default: both the API (FastAPI lifespan) and the worker run them at startup, serialized by `pg_advisory_lock`. The alternative is API only, with the worker waiting.
7. **Integration database.** Default: a throwaway schema per test session (`search_path`) in the dev database from `make dev-db`, so dev data is never touched.

## Context (existing code to reuse)
- `library/domain/models.py`: the `Document` aggregate and its transitions. Phase 1 adds the optional fields `created_app_tid` and `page_count` to `register`.
- `library/application/ports.py`: `DocumentRepository`, `BlobStore`, `JobQueue`. `JobQueue` must change, because it carries no `app_tid` and no job identity.
- `library/application/published.py`: `blob_key(id)` (blobs keyed by UUID), `DocumentFiles`, `DocumentNotFoundError`.
- `shared/telemetry.py`: `current_or_new_app_tid`, `bind_app_tid`, `sql_comment`, `measured`.
- `shared/kpis.py`: **`UPLOADS` (`documents.uploads`, label `outcome`, plus `error_type`) and `JOBS` (`jobs`, labels `kind` and `outcome`) already exist, so the catalog does not change.**
- `tests/fakes.py`: `FakeDocumentRepository`, `FakeJobQueue`, `FakeBlobStore`, `RecordingTelemetry`, and the conformance lines.
- `bootstrap/{container,http,main,settings,telemetry}.py`: wiring, `create_http_app(routers=...)`, `configure_logging`, `JsonLogTelemetry`. The existing test `create_app(build_container(settings))` must not need a database.
- `backend/Dockerfile`: already copies `db/migrations` to `/app/db/migrations`. The worker `CMD` already expects `procurement_app.bootstrap.worker`.
- `docker-compose.yml`: the worker sits behind `profiles: ["pipeline"]`. `Makefile`: `up-all --profile pipeline`, `dev-db`, `test-integration`.
- `scripts/with-dev-env.sh`: points `PROCUREMENT_DATABASE_URL` at `localhost:5432`.
- `pypdfium2` is already an API dependency, used for the page count and the encryption check. `psycopg[pool]` is already a dependency.

## Design
- **Domain** (`library/domain/upload.py`, pure functions):
  - `check_pdf_bytes(data, max_bytes)` checks the `%PDF-` magic bytes and the size.
  - `display_filename(name)` returns the basename only, strips control characters, caps the length at 255, and falls back to `upload.pdf`.
  - Rejection errors: `NotAPdfError`, `FileTooLargeError`, `EncryptedPdfError`, `TooManyPagesError`, `CorruptPdfError`, all subclasses of `UploadRejectedError`.
- **Ports** (`library/application/ports.py`):
  - New `PdfInspector.inspect(data: bytes) -> PdfInfo(page_count, encrypted)`.
  - `JobQueue` changes to `enqueue(document_id, app_tid)`, `claim_next() -> ClaimedJob | None`, `complete(job_id)`, and `fail(job_id, error, *, retry: bool)`.
  - `ClaimedJob` is a frozen dataclass with `job_id`, `document_id`, `app_tid`, `attempts`.
- **Use cases:**
  - `library/application/documents.py` holds `UploadDocument`, `ListDocuments`, `GetDocument`, `GetDocumentFile`, `DeleteDocument`.
  - `library/application/ingestion.py` holds `ProcessNextJob`.
  - `UploadDocument` order: validate (size, magic bytes, inspector, `max_pages`), then compute SHA-256, then check for a duplicate, then `blobs.put(blob_key(id))`, then `repo.save` with `created_app_tid=current_or_new_app_tid()`, then `queue.enqueue`.
  - `UploadDocument` KPIs: a rejection is counted as `UPLOADS{outcome=rejected, error_type=<class>}` and re-raised. Everything else runs inside `measured(t, UPLOADS)`, setting `m.outcome` to `accepted` or `duplicate`.
  - `ProcessNextJob.run_once() -> bool` claims a job, then runs `bind_app_tid(job.app_tid)`. Success path: `start_parsing`, then `start_indexing(page_count)`, then `mark_ready`. It saves after each transition, then calls `complete` and counts `JOBS{kind=ingest, outcome=success}`.
  - `ProcessNextJob` on exception: if `attempts < max_attempts`, it moves the document through `mark_failed(err).requeue()`, calls `fail(retry=True)`, and counts `retried`. Otherwise it calls `mark_failed`, `fail(retry=False)`, and counts `failure`. If the document was deleted meanwhile, it completes the job and logs.
- **Outbound adapters:**
  - `library/adapters/outbound/local/blob_store.py` (`LocalBlobStore`): resolves `root/key` and rejects keys that are absolute, contain `..`, or resolve outside the root. Writes go to a temp file followed by `os.replace`. Deleting a missing key is a no-op.
  - `library/adapters/outbound/postgres/{documents,job_queue}.py`: `PgDocumentRepository` and `PgJobQueue` on a `psycopg_pool.ConnectionPool`.
  - All SQL in those adapters goes through one helper, `_sql(stmt: LiteralString) -> str`, which returns `sql_comment() + stmt`. Queries are parameterized and never built with f-strings. The helper also keeps ruff/bandit S608 from flagging the concatenation.
  - Claim query: `UPDATE jobs SET status='running', locked_at=now(), attempts=attempts+1 WHERE id=(SELECT id FROM jobs WHERE status='queued' OR (status='running' AND locked_at < now()-$stale) ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING …`.
  - `library/adapters/outbound/pdfium/inspector.py` (`PdfiumInspector`): reports the page count and whether a security handler is present. A pdfium load error becomes `CorruptPdfError` or `EncryptedPdfError`.
- **Inbound adapters:**
  - `library/adapters/inbound/http.py` provides `library_router(...)` with sync `def` endpoints for `POST /documents`, `GET /documents`, `GET /documents/{id}`, `GET /documents/{id}/file`, and `DELETE /documents/{id}`.
  - Upload reads at most `max_bytes + 1` bytes. Errors map to 400 or 413 with `{"detail": "<clear message>"}`. Unknown ids return 404.
  - The file endpoint returns a `FileResponse` with `application/pdf`, a safe `Content-Disposition: inline`, and `nosniff`.
  - `library/adapters/inbound/worker.py` provides `run_worker(process, stop: threading.Event, poll_s)`, which polls until stopped.
- **Bootstrap:**
  - `bootstrap/migrations.py` holds `run_migrations(conn, dir)`, about 30 lines. It takes an advisory lock, creates `schema_migrations(filename pk, applied_at)`, and applies the sorted `NNNN_*.sql` files that are not applied yet, each in its own transaction, each statement prefixed with `sql_comment()`.
  - `container.py` gains `library: LibraryModule` (use cases plus the pool). The pool is built with `open=False`, so building the container never connects. The FastAPI lifespan in `main.py` opens the pool and runs migrations.
  - `bootstrap/worker.py` is the `__main__` entry point. It runs `configure_logging`, opens the pool, runs migrations, installs SIGTERM/SIGINT handlers that set the stop event, and calls `run_worker`.
- **Settings:** add `migrations_dir` (default `../db/migrations`; compose sets `/app/db/migrations`), `worker_poll_interval_s=2.0`, `job_max_attempts=2`, and `job_stale_after_s` (default `parse_timeout_s + 300`).
- **Rejected alternative:** a Unit-of-Work port shared by the repository and the queue. It is more abstraction than one call site needs (see question 1). SQLAlchemy and Alembic are also rejected, because plain psycopg plus numbered SQL files is what architecture section 8 specifies.

## Steps
1. **Migration and runner.** Files: `db/migrations/0001_documents_jobs.sql` (columns from architecture section 8; `status` CHECK constraints; `jobs.document_id` FK `ON DELETE CASCADE`; partial index on queued jobs), `bootstrap/migrations.py`, `bootstrap/settings.py`, `backend/.env.example`. Verify: an integration test applies the migrations twice, the second run is a no-op, and `schema_migrations` lists `0001`.
2. **Domain.** Files: `library/domain/upload.py`; `library/domain/models.py` gets optional `created_app_tid` and `page_count` on `register`. Verify: `uv run pytest tests/unit/library -q`.
3. **Ports and fakes.** Files: `ports.py` (`PdfInspector`, `ClaimedJob`, the new `JobQueue` shape); `tests/fakes.py` updates `FakeJobQueue`, adds `FakePdfInspector`, and adds conformance lines. Verify: `uv run mypy .` and `tests/unit/test_fakes.py`.
4. **Use cases.** Files: `library/application/documents.py`, `library/application/ingestion.py`. Verify: new unit tests in `tests/unit/library/test_upload.py` and `test_ingestion.py`, using fakes and `RecordingTelemetry`.
5. **Outbound adapters.** Files: `adapters/outbound/{local,postgres,pdfium}/…`. Verify: unit tests for `LocalBlobStore` (`tmp_path`) and `PdfiumInspector` (small PDFs generated in the test, never fixture files), plus integration tests for the Pg adapters.
6. **HTTP router and worker loop.** Files: `adapters/inbound/{http,worker}.py`. Verify: router tests with `TestClient` against fake-backed use cases; a worker-loop test with a fake `ProcessNextJob` and a pre-set stop event.
7. **Wiring.** Files: `bootstrap/{container,main,worker}.py`. Verify: the existing `test_http_and_bootstrap.py` still passes without a database, and `uv run python -m procurement_app.bootstrap.worker --help`, or importing it, has no side effects.
8. **Compose, Makefile, docs.** Remove the worker's `pipeline` profile and add `PROCUREMENT_MIGRATIONS_DIR` to `x-app`. Drop `--profile pipeline` from `up-all`. Update `docs/codebase-guide.md`, the `db/migrations/README.md` status, and the `main.py` docstring. Verify: `docker compose config` and `make ai-check`.
9. **Gates.** Verify: `make ai-test` is green (including the architecture tests and the 80% coverage gate), then `make test-integration` with the database up.

## Acceptance criteria
- [ ] AC1: Uploading a valid PDF returns `202` and an id. The row has `status=queued`, and after the worker runs it has `status=ready` with `page_count` set.
- [ ] AC2: A non-PDF (bad magic bytes), a corrupt PDF, an encrypted PDF, and a PDF over `max_pages` each return `400` with a clear message. An over-size file returns `413`. In every rejected case, no row, no job, and no blob is created.
- [ ] AC3: Uploading the same bytes twice returns the same id, and only one row, one job, and one blob exist. Two concurrent identical uploads also yield one row: a unique-violation on `sha256` falls back to the existing document.
- [ ] AC4: `DELETE` removes the row, its jobs (cascade), and its blob, then returns `204`. An unknown id returns `404` for `DELETE`, `GET /{id}`, and `GET /{id}/file`.
- [ ] AC5: `GET /api/documents` lists documents with their status. `GET /{id}/file` returns the original bytes as `application/pdf`.
- [ ] AC6: Two workers never claim the same job (`FOR UPDATE SKIP LOCKED`). An integration test proves this with two threads and separate connections claiming N jobs: N distinct claims and no duplicates.
- [ ] AC7: The upload's `app_tid` is stored on the `jobs` row and in `documents.created_app_tid`. The worker binds it while processing: a unit test sees `current_app_tid()` equal to the job's id inside every repository save, and the JSON log lines of that job carry it.
- [ ] AC8: Every SQL statement in the Pg adapters and the migration runner starts with `sql_comment()`. This is checked two ways: an AST test that every `execute()` argument goes through `_sql(...)`, and an integration test with a recording cursor that sees `/* app_tid='…' */` under `bind_app_tid`.
- [ ] AC9: `RecordingTelemetry` records `documents.uploads` with `outcome` equal to `accepted`, `duplicate`, and `rejected` (with `error_type`), and records `jobs{kind=ingest}` with `success`, `retried` (first failure), and `failure` (after `job_max_attempts`). No ids appear in labels.
- [ ] AC10: A filename like `../../etc/x.pdf` is stored only as a display name, and the blob path is always `documents/<uuid>.pdf` under `blob_dir`.
- [ ] AC11: The worker runs in the default `docker compose up` (no profile), and `make up-all` has no `--profile` flag. `make ai-test` is green.

## Tests: unit (fakes, `make ai-test`) vs integration (`@pytest.mark.integration`)
- **Unit tests:** domain validation, the `Document` fields, all use cases (with fakes and `RecordingTelemetry`), app_tid binding in the worker, retry and failure handling, the router (`TestClient` with fake-backed use cases), `LocalBlobStore`, `PdfiumInspector` (PDFs generated in the test, including an encrypted one built with pypdfium2), the AST check for `sql_comment`, and the worker loop.
- **Integration tests:** the migration runner (idempotent), `PgDocumentRepository` round trip, `PgJobQueue` enqueue/claim/complete/fail plus stale reclaim, SKIP LOCKED concurrency, the `sql_comment` recording cursor, the sha256 unique-violation fallback, and the cascade delete.

## Edge cases and risks
- **Empty or nil input:** a zero-byte file, a missing `file` field (422 from FastAPI), and an empty or whitespace filename are all handled.
- **Concurrency:** SKIP LOCKED covers the claim. A worker that crashes leaves a `running` job, which is reclaimed after `job_stale_after_s`. A document deleted mid-ingestion makes the worker skip it. Duplicate uploads racing each other are handled by the unique constraint.
- **Migrations and rollback:** migrations are forward-only. Rollback in dev is `make unsetup ARGS=--volumes`. The advisory lock prevents the API and the worker from racing on the migration. A `0001` that has been applied must never be edited.
- **File size:** the upload reads at most `max_bytes + 1` bytes, so up to 100 MB is held in memory per request, which is acceptable for a single user. Keep `nginx client_max_body_size` in sync with `max_upload_mb`.
- **Encrypted or corrupt PDFs:** pdfium errors map to 400, never 500. Malicious PDFs are opened only through pdfium, in the API, for the page count. Phase 2 moves heavy parsing to the sandboxed worker.
- **Blob path safety:** keys always come from `blob_key(uuid)`. The store additionally rejects any path that escapes the root. Filenames are never used as paths.
- **Postgres availability for tests:** `make up` does not publish port 5432, so integration tests need `make dev-db`. **Never run `dev-db` while the stack's `db` is running: both use the `pgdata` volume.**
- **Coverage gate:** the Pg adapter code runs only in integration tests and could push coverage below 80%. Keep the adapters thin. Do not lower `AI_COV_MIN`.
- **Sandbox:** agents may be unable to run Docker or reach `localhost:5432`. Integration tests and `docker compose up` may have to be run by the human; report this as a gap rather than skipping silently.
- **Backwards compatibility:** the `JobQueue` port changes shape, but it has no adapter yet, so only `FakeJobQueue` changes. The worker image is now built by `make up`, and it is large (Docling and PyTorch).
- **AuthZ:** none by design (local only, `127.0.0.1`). CORS already allows `DELETE`.
- **Future idea (not now):** a `DocumentReady` domain event for later contexts.

Plan ready for human review: .ai/runs/20261202-phase1-document-upload/01-plan.md
