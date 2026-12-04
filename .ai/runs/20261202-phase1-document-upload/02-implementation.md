# Implementation notes: 20261202-phase1-document-upload

Branch `feat/phase1-document-upload`, nothing committed. Plan `01-plan.md` unchanged. Steps 1 to 9 done in order; the plan's 7 open questions use the default answers.

## Files changed
Paths are relative to `procurement-app/`; `src/` is `backend/src/procurement_app/`, `tests/` is `backend/tests/`.

| File | Change |
|------|--------|
| `db/migrations/0001_documents_jobs.sql` | New. `documents` and `jobs` tables (status CHECKs, unique sha256, `jobs.document_id` FK `ON DELETE CASCADE`, `app_tid` columns, partial index on queued jobs). |
| `src/bootstrap/migrations.py` | New. `run_migrations(conn, dir)` (advisory lock, `schema_migrations`, one transaction per file, `sql()` on every statement) and `migrate_database(url, dir)`. |
| `src/bootstrap/settings.py`, `backend/.env.example` | New settings: `migrations_dir`, `worker_poll_interval_s`, `job_max_attempts`, `job_stale_after_s` (`stale_after_s` = `parse_timeout_s + 300` by default), `max_upload_bytes`. |
| `src/library/domain/upload.py` | New. `check_pdf_bytes`, `display_filename`, `UploadRejectedError` and its 5 subclasses. |
| `src/library/domain/models.py` | `Document.register(..., *, created_app_tid=None, page_count=None)` and the field `created_app_tid`, both validated. |
| `src/library/application/ports.py` | New `PdfInspector`, `PdfInfo`, `ClaimedJob`, `DuplicateDocumentError`. `JobQueue` is now `enqueue(document_id, app_tid)`, `claim_next() -> ClaimedJob \| None`, `complete(job_id)`, `fail(job_id, error, *, retry)`. |
| `src/library/application/documents.py` | New. `UploadDocument`, `ListDocuments`, `GetDocument`, `GetDocumentFile`, `DeleteDocument`. |
| `src/library/application/ingestion.py` | New. `ProcessNextJob`. |
| `src/library/adapters/outbound/local/blob_store.py` | New. `LocalBlobStore`. |
| `src/library/adapters/outbound/pdfium/inspector.py` | New. `PdfiumInspector`. |
| `src/library/adapters/outbound/postgres/{sql,documents,job_queue}.py` | New. `sql()` helper, `PgDocumentRepository`, `PgJobQueue`. |
| `src/library/adapters/inbound/{http,worker}.py` | New. `library_router(...)` and `run_worker(...)`. |
| `src/bootstrap/container.py`, `main.py`, `worker.py`, `http.py` | `LibraryModule`/`build_library` and `Container.library`; API lifespan (migrate, open pool, close pool) and the documents router; worker entry point (`python -m procurement_app.bootstrap.worker`, with `--help`); `create_http_app(lifespan=...)`. |
| `docker-compose.yml`, `Makefile` | The worker's `pipeline` profile is removed and `PROCUREMENT_MIGRATIONS_DIR=/app/db/migrations` is set in `x-app`. `--profile pipeline` is dropped from `up-all`. |
| `docs/codebase-guide.md`, `db/migrations/README.md`, `docs/architecture.md` | Docs updated. `architecture.md` has one table cell that said the worker "sits behind the `pipeline` profile". |
| `tests/fakes.py`, `tests/unit/test_fakes.py` | `FakeJobQueue` is rewritten for the new port, plus `FakePdfInspector` and `FakeJob`. `FakeDocumentRepository.save` now raises `DuplicateDocumentError` like Postgres. Conformance lines added. |
| `tests/pdfs.py` | New test helper. Builds valid, many-page and RC4-encrypted PDFs in code. |
| `tests/unit/library/test_{upload_rules,upload,ingestion,documents_api,local_blob_store,pdfium_inspector,worker_loop,sql_comment_usage}.py`, `tests/unit/test_wiring.py` | New unit tests. |
| `tests/integration/{conftest,test_migrations,test_pg_adapters,test_api_flow}.py` | New integration tests (`@pytest.mark.integration`). |

## Key decisions
- **Atomic insert (Q1, default):** `UploadDocument` writes in the order blob, `save`, `enqueue`. If `save` or `enqueue` fails, it removes the blob (and the row, for an `enqueue` failure). Cleanup errors are logged and the original error is re-raised.
- **Race on identical bytes (AC3):** the Pg adapter turns a `documents_sha256_key` violation into `DuplicateDocumentError`. `UploadDocument` drops its blob and returns the winner with `duplicate=True`. The fake repo behaves the same way.
- **Duplicate:** returns 200 with `duplicate: true`, new uploads return 202. A duplicate of a failed document is returned unchanged.
- **KPIs:** a rejection counts `UPLOADS{outcome=rejected, error_type}`. An unexpected error during validation counts `failure`. Everything else runs inside `measured()` with `accepted` or `duplicate`. `JOBS{kind=ingest}` counts `success`, `retried` and `failure`; the last two also carry `error_type`, which `JOBS` declares. No ids appear in labels.
- **Worker crash recovery:** `_restart()` in `ProcessNextJob` turns a document found in `parsing` or `indexing` (a reclaimed job) into `queued`. It also requeues `ready` or `failed` documents, which a later re-index needs. Without it, a reclaimed job would raise `IllegalTransitionError`.
- **`app_tid`:** `UploadDocument` calls `current_or_new_app_tid()` once and uses the value for both `documents.created_app_tid` and `jobs.app_tid`. The worker binds `job.app_tid`, or a fresh id if the column is NULL. The Pg claim query also reclaims `running` jobs older than `stale_after_s`.
- **Pool is autocommit.** Each adapter statement is its own transaction. This is enough because there are no multi-statement writes (cascade delete is one statement). `run_migrations` requires an autocommit connection and opens its own transaction per file.
- **Delete order:** row first (jobs cascade), then blob. A blob error is logged, not raised, because the user-visible delete already succeeded.
- **File endpoint:** serves any existing document (Q5). The router answers 404 if the blob is missing on disk, so the `FileResponse` never crashes. `Content-Disposition` is `inline` with the encoded display name, plus `X-Content-Type-Options: nosniff`.
- **Encrypted test PDFs:** pypdfium2 cannot write encrypted files, so `tests/pdfs.py` builds a standard-handler RC4-40 PDF by hand (about 40 lines). pdfium opens it with an empty password, which covers the owner-password-only case. With a user password pdfium raises `FPDF_ERR_PASSWORD`, which covers the other path. Both map to `EncryptedPdfError`.
- **Integration database (Q7):** each session creates a throwaway schema and sets `search_path` through the connection `options`. The dev tables are never touched. The tests fail loudly with a clear message when `PROCUREMENT_DATABASE_URL` is unset (no silent skip).

## Deviations from plan
- **SQL helper name and place:** the plan says one `_sql(...)` helper. I made it `sql()` in `library/adapters/outbound/postgres/sql.py`. `bootstrap/migrations.py` imports it too, so the three call sites share one definition instead of three copies. The AST test checks for `sql(...)`. mypy does not enforce `LiteralString`; only pyright-style checkers do. The annotation documents the intent, and the AST test enforces the "always through `sql()`" rule.
- **Extra port exception:** `DuplicateDocumentError` is new. It is needed for the sha256-race fallback (AC3) and is not named in the plan.
- **`ClaimedJob.app_tid` is `str | None`** (the plan says `str`) so a job row with a NULL `app_tid` cannot crash the worker.
- **Settings:** `job_stale_after_s` is `int | None` plus a `stale_after_s` property, because the plan's "default `parse_timeout_s + 300`" depends on another field.
- **`create_http_app` gained an optional `lifespan` argument** (not listed in the plan) so migrations run at server start instead of at app construction. This keeps `create_app(build_container(settings))` database-free.
- **`GetDocumentFile`** is its own use case (the plan lists it in `documents.py`; it returns path plus display name).
- **`docs/architecture.md`:** one table cell edited (see Files changed). The plan only named `codebase-guide.md`, the migrations README and the `main.py` docstring.
- **Tests beyond the plan:** `tests/pdfs.py`, `tests/unit/test_wiring.py` (lifespan and worker `main()` with fakes), and `tests/integration/test_api_flow.py` (the real app over HTTP plus a second startup).

## Gate results
Backend commands were run with `backend/.venv/bin/python -m ...`.
- `make ai-test`: **green** (ran outside the sandbox, because the sandbox blocks vitest from reading `frontend/.env`).
  - ruff check: pass. ruff format --check: 104 files formatted. mypy strict: no issues in 102 files.
  - pytest: **255 passed, 25 integration tests deselected**. Coverage gate (80%): **96.22%**. The gaps are the Pg adapters and `migrations.py`, which only run in integration tests.
  - frontend typecheck: pass. Frontend tests: 6 passed. The vitest run rewrote `frontend/tsconfig.tsbuildinfo`; I restored it with `git checkout`.
- Integration tests (**25 passed**, 5 consecutive runs stable): run against a **throwaway local Postgres 16** (Homebrew, started with `initdb`/`pg_ctl` in `/tmp`, bound to 127.0.0.1 on port 55433, now stopped and deleted). **Not** run via `make dev-db` or `make test-integration`, and **not** against the `pgvector/pgvector:pg17` image. Unit + integration together: 280 passed, 99% total coverage (missing lines: `worker.py:56`, `inspector.py:38`, `documents.py:73`, one branch in `telemetry.py`).
- Mutation check: removing `FOR UPDATE SKIP LOCKED` from the claim query made `test_two_workers_never_claim_the_same_job` fail 3 out of 3 runs. It was restored afterwards.
- Real-process smoke (same throwaway Postgres): the API lifespan applied `0001`. A client upload with `X-App-Tid` returned 202. `python -m procurement_app.bootstrap.worker` claimed the job, logged with that `app_tid`, set the document to `ready` and the job to `done`, and exited cleanly on SIGTERM.
- `python -m procurement_app.bootstrap.worker --help` prints usage with no side effects (covered by a unit test).
- `make ai-check`: pass. `docker compose --env-file .env.example config --services` lists `db, api, web, worker` with no profile, and the worker now has `PROCUREMENT_MIGRATIONS_DIR`.

## Not done / needs the human or tester
- **Docker not run.** `make dev-db`, `docker compose up` and `make test-integration` were not run, as instructed. Image builds (including the worker image with Docling) and `docker compose config` against the real `.env` are unverified. I did not read `.env` files. `docker compose config` with the real `.env` failed with EPERM in the sandbox.
- AC11 (worker in the default `docker compose up`) is verified only by the compose file contents. A real `make up` is not verified.
- `make ai-security` was not run (the plan puts it in the security stage).

## Fix loops
Loop 1 (security FAIL): see "Loop 1 fixes" at the end.

## Follow-ups (out of scope)
- A job that crashes its worker is reclaimed after `stale_after_s` and its `attempts` keeps growing, but nothing stops the loop (`attempts > job_max_attempts` is only checked on failures the worker catches). A guard that fails such jobs is needed before phase 2 (Docling can OOM the worker).
- Upload reads at most `max_bytes + 1` into memory, but Starlette spools the whole multipart body to disk first. nginx `client_max_body_size` (already 100 MB) is the real cap.
- The worker logs under the logger name `__main__` when run with `-m`. Cosmetic; could use a fixed logger name.
- `stage_progress`, the retry/re-index endpoint, `/api/ready`, and publishing `ListDocuments` to qa remain for later phases (plan non-goals). The `documents.stage_progress` column exists but is unused.
- `Settings.migrations_dir` defaults to `../db/migrations`, which assumes the working directory is `backend/`. Compose overrides it; `scripts/with-dev-env.sh` runs from `backend/`.

## Loop 1 fixes
Input: `04-security-report.md` (Verdict FAIL) and `03-test-report.md` (PASS, with the crash-loop risk listed under Gaps). Fixed in the order the orchestrator gave. Finding IDs are the security report's.

| ID | Change | Covered by |
|----|--------|------------|
| S1 (High) | New `library/adapters/outbound/pdfium/lock.py` with one documented module-level `PDFIUM_LOCK = threading.Lock()` (the only module-level state; the phase 6 renderer must use it too). `PdfiumInspector.inspect` holds it from open to close (`_read`). The test helper `tests/pdfs.py::make_pdf` takes the same lock. | `tests/unit/library/test_pdfium_inspector.py::test_parallel_inspections_are_all_classified_correctly` (32 threads behind a barrier, 600 inspections of test-generated 300- and 3-page valid PDFs, an owner-password PDF, a user-password PDF, a truncated and a fake PDF; every result must match, and pdfium must still work afterwards) and `::test_inspect_waits_for_the_shared_pdfium_lock` (inspect blocks while the lock is held). Mutation check: with the lock replaced by `nullcontext`, both tests fail. |
| S5 | `JobQueue.fail_abandoned(error) -> list[ClaimedJob]` (new port method). `PgJobQueue(pool, stale_after_s, *, max_attempts)`: the claim query reclaims an abandoned `running` job only while `attempts < max_attempts`; `fail_abandoned` sets abandoned jobs with `attempts >= max_attempts` to `failed` with `last_error` (`FOR UPDATE SKIP LOCKED`, so two workers never take the same one). `ProcessNextJob.run_once` calls `fail_abandoned` first, then, with the job's `app_tid` bound, logs an error, counts `JOBS{kind=ingest, outcome=failure, error_type=WorkerStopped}` and saves the document as `failed` via `mark_failed(WORKER_STOPPED)` ("processing stopped unexpectedly on every attempt; the file was not processed"). Then it claims as before. The container passes `settings.job_max_attempts` to both the queue and the use case. `FakeJobQueue` gains `max_attempts` and `FakeJob.stale` (simulates a dead worker). | Unit (fakes): `test_ingestion.py::test_a_job_that_crashes_the_worker_every_time_is_given_up`, `::test_a_crashed_job_with_attempts_left_is_retried_and_finishes`, `::test_giving_up_binds_the_upload_tid_and_still_processes_the_next_job`, `::test_giving_up_a_deleted_document_only_counts_the_failure`; `test_fakes.py::test_library_fakes` (fake honesty). Integration (`@pytest.mark.integration`, real Postgres): `test_pg_adapters.py::test_abandoned_job_without_attempts_left_is_failed_not_reclaimed`, `::test_crash_looping_job_ends_with_a_failed_document`. **Not run:** nothing listens on localhost:5432 (checked with `pg_isready`, also with full network). |
| S3 | `bootstrap/http.py`: `is_cross_site(...)` plus a `reject_cross_site` middleware that answers 403 `"requests from other websites are not allowed"` before the body is read. It applies to every state-changing method (POST, PUT, PATCH, DELETE), so `POST /api/documents` and `DELETE` are both covered. Rule: `Sec-Fetch-Site` `same-origin` or `none` passes; otherwise a present `Origin` must be in `cors_origins`; a `Sec-Fetch-Site` without `Origin` is rejected; a request with neither header (curl) passes. | `test_documents_api.py::test_upload_started_by_another_website_is_403_and_stores_nothing` (5 cases: cross-site with and without Origin, another local port, Origin only, `Origin: null`; nothing stored, no upload KPI), `::test_upload_from_the_app_itself_or_without_browser_headers_is_accepted` (6 cases: no headers, nginx same-origin with `Origin: http://localhost:8080`, Vite proxy, `none`, configured CORS origin), `::test_cross_site_delete_is_403_but_reads_are_not_blocked`. |
| S4 | `TrustedHostMiddleware` (outermost) allows `LOCAL_HOSTS` (`localhost`, `127.0.0.1`, always) plus the new setting `allowed_hosts` (default `["localhost", "127.0.0.1"]`, JSON list in env like `cors_origins`; entries must look like host names, `*.domain` allowed, bare `*` rejected). `create_http_app(allowed_hosts=...)`, `create_app` passes the setting, `backend/.env.example` documents `PROCUREMENT_ALLOWED_HOSTS`. Test clients now use `base_url="http://localhost"` (Starlette's default `testserver` host is rightly rejected): `test_documents_api.py`, `test_telemetry.py`, `test_wiring.py`, `test_http_and_bootstrap.py`, `integration/test_api_flow.py`. nginx config unchanged. | `test_documents_api.py::test_only_known_host_names_are_served` (7 hosts: localhost with and without port, 127.0.0.1:8000, an `allowed_hosts` entry → 200; `evil.example`, with port, `localhost.evil.example` → 400), `test_http_and_bootstrap.py::test_api_serves_only_the_configured_host_names` (setting read from the environment through `create_app`, wildcard entry, `testserver` rejected), `::test_allowed_hosts_reject_wildcards_and_junk`. |
| S6 | `ingestion.py`: `documents.error` gets only fixed messages chosen by `user_message(exc)`: `IllegalTransitionError` → "the document changed while it was being processed", `OSError` (connection and file errors) → "processing failed because storage or the database was unavailable", anything else → "processing failed because of an internal error"; crash loops get `WORKER_STOPPED` (S5). The exception text (truncated to 500) stays in `jobs.last_error` and the log (`logger.exception`). The KPI `error_type` is still the class name. | `test_ingestion.py::test_document_error_is_a_fixed_message_never_the_exception_text` (5 error classes; exception text with paths/SQL never reaches the document, but is in `jobs.last_error`), `::test_failure_detail_in_the_job_is_truncated` (was `test_failure_message_is_truncated`), `::test_failure_is_retried_once_then_final` (now asserts the fixed message on the document and the detail in the job). |

### Deviations in loop 1
- **S3 rule differs slightly from the brief's wording.** The brief said: 403 if `Sec-Fetch-Site` is present and not `same-origin`/`none`, **or** `Origin` is present and not allowed. Taken literally, this rejects the app's own uploads in Docker: behind nginx the browser sends `Sec-Fetch-Site: same-origin` with `Origin: http://localhost:8080`, which is not in `cors_origins` (default `http://localhost:5173`). So `same-origin`/`none` passes without looking at `Origin` (a page cannot forge `Sec-Fetch-Site`; DNS rebinding, the one way to fake same-origin, is now blocked by S4). The second difference: a `same-site`/`cross-site` request whose `Origin` is in `cors_origins` passes, because those origins are trusted by configuration. Every other case matches the brief, and curl with no headers still works.
- **S3 scope:** applied to all state-changing methods, not only `POST /api/documents`. It is the same amount of code and also covers `DELETE` and future routes. Safe methods (GET/HEAD/OPTIONS) are untouched.
- **S5 port shape:** `max_attempts` is a `PgJobQueue` constructor argument (next to `stale_after_s`, the other reclaim policy), not a `claim_next` argument, so `claim_next()` keeps its signature. Both values come from `Settings` in the container.
- **HTTP KPI label for 403s:** a cross-site rejection is answered before routing, so its `http.requests` label is `route="unmatched"`. That is low cardinality and does not leak ids.

### Gate results (loop 1)
- `make ai-test` (outside the sandbox, for vitest): **green**. ruff check pass, ruff format 106 files formatted, mypy strict: no issues in 104 files, pytest **312 passed, 27 deselected** (integration), coverage **96.18%** (gate 80%), frontend typecheck pass, frontend tests 6 passed. `frontend/tsconfig.tsbuildinfo` rewritten by the run was restored with `git checkout`.
- `pytest tests/unit/library/test_pdfium_inspector.py tests/unit/library/test_documents_api.py` three times in a row: 54 passed each time (no flakiness in the threaded test).
- `pytest -m integration --collect-only`: 27 collected (25 before + 2 new). **Integration tests not run:** no Postgres on localhost:5432; `make dev-db` and Docker were not used, as instructed. The 2 new tests and the 8 updated `PgJobQueue(..., max_attempts=2)` constructors need a run with `make dev-db` + `make test-integration`.
- `bandit -ll -r src`: no medium/high findings. `make ai-check`: pass. No `.env` file was opened.

### Accepted follow-ups (deferred in loop 1, with reason)
- **S2 (PDF parsing isolation):** planned for phase 2, where untrusted parsing moves into the sandboxed worker (or a subprocess with timeout and `rlimit`). S1's lock already limits PDFium in the API to one file at a time. A human should confirm the acceptance in the security report.
- **S7 (multipart spooling, no early `Content-Length` check):** nginx `client_max_body_size 100m` is the only way in under compose and the API publishes no port. The S3 check now rejects cross-site bodies before they are read. *(The brief listed "S7 list pagination"; in the report that is S8, below.)*
- **S8 (`GET /api/documents` unpaginated):** single-user library; add `limit`/`offset` before the phase 5 library UI.
- **S9 (no fencing on `complete`/`fail`):** the brief called this "S8 ownership token". With the single worker model and `stale_after_s` = parse timeout + 300 s, a slow-but-alive worker losing its job is unlikely. Add `AND attempts = %s` before running several workers.
- **S10 (migration advisory lock without timeout):** informational; a hung migrator only blocks startup, which is visible. Add `SET lock_timeout` later.
- **S4 nginx follow-up:** nginx still has no `server_name` and forwards `Host $host` (no port). That is fine now that the API checks `Host`. Optionally add `server_name localhost 127.0.0.1;` plus a `default_server` block that returns 444, so unknown hosts stop at nginx. Anyone opening the app by LAN name or IP must add it to `PROCUREMENT_ALLOWED_HOSTS`. IPv6 `[::1]` is not in `LOCAL_HOSTS` (Starlette's host parsing does not handle bracketed IPv6 literals).
- **S5 residual:** `fail_abandoned` and the document update are two statements. If the worker dies or the database fails between them, the job is `failed` while the document still says `parsing`/`indexing`. The window is tiny; fix it together with S9, or with a periodic "document active but no active job" sweep.
- **S6 residual:** rows written before this change can still hold raw text in `documents.error` (dev databases only; nothing has shipped). No data migration.
- S11 (CSP sandbox on the file response) and S12 (`make ai-security` sandbox write failure) are untouched: no action required and tooling, respectively.

Implementation ready for tester (loop 1): .ai/runs/20261202-phase1-document-upload/02-implementation.md
