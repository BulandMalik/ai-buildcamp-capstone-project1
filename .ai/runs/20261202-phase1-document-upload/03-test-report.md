# Test report: 20261202-phase1-document-upload

Branch `feat/phase1-document-upload`, uncommitted changes reviewed (`git status`, `git diff`).
Tests in `backend/tests/` (paths below are relative to it). Production code was not changed.

## Acceptance criteria coverage
| AC | Test(s) | Result |
|----|---------|--------|
| AC1 | `unit/library/test_documents_api.py::test_upload_returns_202_and_the_document_can_be_read_back`, `unit/library/test_upload.py::test_valid_upload_registers_blob_document_and_job`, `unit/library/test_ingestion.py::test_job_walks_the_document_to_ready`; integration: `test_pg_adapters.py::test_upload_then_worker_makes_the_document_ready`, `test_api_flow.py::test_upload_worker_list_file_delete` | pass (unit). Integration not run by the tester (see Gaps). |
| AC2 | `test_documents_api.py::test_rejected_uploads_return_a_clear_error_and_store_nothing` (text, empty, corrupt, owner-locked, password, too-many-pages → 400; too-big → 413; each asserts no row, no job and no file on disk, using the real `PdfiumInspector` and `LocalBlobStore`), **new** `test_oversized_non_pdf_is_413_and_stores_nothing`, `test_upload.py::test_bad_bytes_are_rejected_and_nothing_is_stored`, `::test_inspected_files_are_rejected`, `::test_corrupt_pdf_from_the_inspector_is_rejected`, `test_pdfium_inspector.py` (all); integration: `test_api_flow.py::test_duplicates_and_rejections_leave_one_row_and_no_extra_blobs` | pass (unit) |
| AC3 | `test_documents_api.py::test_duplicate_upload_returns_200_with_the_same_id` (one row, one job, one file), `test_upload.py::test_same_bytes_twice_return_the_same_document`, `::test_concurrent_identical_upload_falls_back_to_the_existing_document` (unique-violation fallback, loser's blob removed), `::test_duplicate_error_without_a_winner_is_raised`; integration: `test_pg_adapters.py::test_same_sha256_under_another_id_is_a_duplicate`, `::test_identical_uploads_racing_yield_one_row_one_job_one_blob` (6 threads, barrier) | pass (unit). Integration race not run by the tester. |
| AC4 | `test_documents_api.py::test_delete_removes_document_and_blob_then_404`, `::test_unknown_id_is_404_everywhere` (GET, GET /file, DELETE), `test_upload.py::test_delete_removes_row_and_blob`, `::test_delete_survives_a_blob_error`; integration: `test_pg_adapters.py::test_deleting_a_document_cascades_to_its_jobs`, `::test_delete_removes_row_jobs_and_blob` | pass (unit) |
| AC5 | `test_documents_api.py::test_upload_returns_202_and_the_document_can_be_read_back` (list with status), `::test_file_endpoint_returns_the_original_bytes_even_before_ingestion` (bytes, `application/pdf`, `nosniff`, `inline`), `::test_download_header_encodes_the_display_name`, `::test_file_missing_on_disk_is_404` | pass |
| AC6 | integration: `test_pg_adapters.py::test_two_workers_never_claim_the_same_job` (40 jobs, 2 threads behind a `Barrier`, each `claim_next` borrows its own pool connection, so concurrent claims use separate connections; asserts 40 distinct claims and `attempts = 1` everywhere), `::test_abandoned_running_job_is_claimed_again_after_the_stale_timeout`, `::test_enqueue_claim_complete` | **not run by the tester** (no Postgres). Reviewed: the test is real. The implementer reports it failed 3/3 with `SKIP LOCKED` removed. |
| AC7 | `test_upload.py::test_valid_upload_registers_blob_document_and_job` (same tid on `created_app_tid` and the job), `test_documents_api.py::test_upload_tid_from_the_client_header_is_stored_on_document_and_job`, `test_ingestion.py::test_upload_tid_is_bound_for_every_save_and_restored_after` (`current_app_tid()` inside each save), `::test_log_lines_of_the_job_carry_the_upload_tid`, **new** `::test_failure_log_lines_also_carry_the_upload_tid`, `::test_job_without_a_tid_gets_a_fresh_one`; integration: `test_pg_adapters.py::test_upload_then_worker_makes_the_document_ready` and `test_api_flow.py` check `jobs.app_tid` and `documents.created_app_tid` in SQL | pass (unit) |
| AC8 | `unit/library/test_sql_comment_usage.py::test_every_execute_goes_through_sql` (AST, over `postgres/*.py` and `bootstrap/migrations.py`), `::test_the_checker_catches_a_bare_statement`, `::test_sql_prefixes_the_bound_app_tid`, **new** `::test_no_other_psycopg_statement_api_bypasses_sql` (`executemany`, `copy`, `stream`), **new** `::test_only_the_sql_helper_calls_sql_comment`; integration (recording cursor): `test_pg_adapters.py::test_every_adapter_statement_starts_with_the_app_tid_comment`, `test_migrations.py::test_runner_statements_carry_the_app_tid_comment` | pass (AST half). Recording-cursor half not run by the tester. |
| AC9 | `test_upload.py` (exact label dicts: `accepted`, `duplicate`, `rejected` + `error_type`, `failure` + `error_type`), `test_ingestion.py::test_failure_is_retried_once_then_final` (`retried` then `failure` after `job_max_attempts`), `::test_job_walks_the_document_to_ready` (`success`), **new** `test_ingestion.py::test_job_kpi_labels_carry_no_ids_or_tids`, **new** `test_documents_api.py::test_kpi_label_values_never_carry_ids_tids_or_filenames` (every label value of every KPI, HTTP included, is checked against the document id, the tid and the filename) | pass |
| AC10 | `test_upload.py::test_hostile_filename_is_only_a_display_name`, `test_documents_api.py::test_hostile_filename_never_reaches_the_filesystem`, **new** `::test_any_filename_is_stored_at_documents_uuid_pdf` (7 hostile names over HTTP: dot-dot, backslash, absolute, `..`, NUL, nested, 600 chars; the only file on disk is `documents/<uuid>.pdf`), `test_upload_rules.py::test_display_filename_is_a_safe_basename`, `test_local_blob_store.py::test_keys_that_escape_the_root_are_rejected`, `::test_symlink_escaping_the_root_is_rejected` | pass |
| AC11 | **new** `unit/test_deployment_config.py` (worker service has no `profiles`, and no other service does either; `api` and `worker` get `PROCUREMENT_MIGRATIONS_DIR=/app/db/migrations`; the worker image copies `db/migrations` and runs `procurement_app.bootstrap.worker`; `make up` and `make up-all` recipes have no `--profile`). `make ai-test`: backend green, frontend typecheck green, frontend vitest blocked by the sandbox (see below). | pass (static). Real `docker compose up` not run (forbidden for this run). |

### Plan "Steps" verification items
| Step | Verification | Result |
|------|--------------|--------|
| 1 | Migrations twice, second a no-op, `schema_migrations` lists `0001` | Test exists (`test_migrations.py::test_migrations_apply_once_and_the_second_run_is_a_noop`, plus `test_api_flow.py::test_a_second_startup_applies_no_migrations_and_keeps_data`). Not run (no Postgres). |
| 2 | `pytest tests/unit/library` | pass |
| 3 | `mypy .`, `tests/unit/test_fakes.py` | pass |
| 4 | `test_upload.py`, `test_ingestion.py` with fakes and `RecordingTelemetry` | pass |
| 5 | `LocalBlobStore` (`tmp_path`), `PdfiumInspector` (PDFs built in code by `tests/pdfs.py`, no fixture files) | pass. Pg adapter integration tests not run. |
| 6 | Router via `TestClient` with fakes; worker loop with a pre-set stop event | pass (`test_documents_api.py`, `test_worker_loop.py::test_stopped_before_start_never_polls`) |
| 7 | `test_http_and_bootstrap.py` without a database; worker `--help` has no side effects | pass (`test_wiring.py::test_building_the_container_does_not_connect`, `::test_worker_module_help_has_no_side_effects`) |
| 8 | `docker compose config`, `make ai-check` | `make ai-check`: pass. `docker compose config` **not run**: it resolves `env_file` (`backend/.env`), which agents must not read. Replaced by the static compose test above. |
| 9 | `make ai-test` green; `make test-integration` with the database up | Backend part green; `make test-integration` not run (see Gaps). |

## Edge cases covered
- Zero-byte file (400 "empty"), missing `file` field (422), malformed id (422), empty, whitespace-only, `..` and `None` filenames (fall back to `upload.pdf`), filename capped at 255 characters.
- Over-size is checked before the magic bytes (413 even for non-PDF content), and the router reads at most `max_bytes + 1` bytes.
- Owner-password-only PDF and user-password PDF both rejected as encrypted (real pdfium, PDFs built in the test). Truncated PDF counted as corrupt. Page limit is inclusive.
- Cleanup: `save` failure removes the blob; `enqueue` failure removes the row and the blob; a cleanup error is logged and the original error is raised.
- Worker: empty queue, deleted document (job completed, no KPI), document deleted while failing, transient error then success, `max_attempts=1`, a job reclaimed after a crash while `parsing` or `indexing`, error text truncated to 500 characters, a job with no `app_tid` gets a fresh one, a failing pass does not stop the loop.
- Blob store: atomic overwrite, no temp files left after a failed write, missing-key delete is a no-op, absolute, `..`, backslash, NUL and symlink escapes rejected.
- Settings: invalid `job_max_attempts`, `worker_poll_interval_s` and `job_stale_after_s` rejected; `stale_after_s` defaults to `parse_timeout_s + 300`.

## Command output (summary)
```
make ai-test                                  (in the sandbox)
  ruff check: All checks passed!
  ruff format --check: 104 files already formatted
  mypy: Success: no issues found in 102 source files
  pytest: 255 passed, 25 deselected; coverage 96.22% (gate 80%)
  frontend typecheck: pass
  frontend tests: FAILED TO START: EPERM opening frontend/.env (sandbox), so make exited 2

After adding the tester's tests, run directly with backend/.venv/bin/python -m ...:
  ruff check .: All checks passed!
  ruff format --check .: 105 files already formatted
  mypy .: Success: no issues found in 103 source files
  pytest --cov --cov-fail-under=80: 277 passed, 25 deselected; coverage 96.22%
    (run twice back to back, identical results; no flakiness)
  npm --prefix frontend run typecheck: pass (frontend/tsconfig.tsbuildinfo it rewrote was restored)
  make ai-check: pass

pytest -m integration --collect-only: 25 tests collected
pytest -m integration (no PROCUREMENT_DATABASE_URL): fails loudly with
  "PROCUREMENT_DATABASE_URL is not set. Start Postgres with `make dev-db` ..." (no silent skip)
Postgres probe (pg_isready on 127.0.0.1:5432, 5433, 55432, 55433): no response
```
Coverage gaps are only the Pg adapters (`documents.py` 49%, `job_queue.py` 62%) and `migrations.py` (26%), which run only in the integration suite.

## Tests added by the tester
- `unit/test_deployment_config.py` (new, 5 tests): AC11.
- `unit/library/test_documents_api.py`: `test_oversized_non_pdf_is_413_and_stores_nothing` (AC2), `test_any_filename_is_stored_at_documents_uuid_pdf` ×7 (AC10), `test_kpi_label_values_never_carry_ids_tids_or_filenames` (AC9).
- `unit/library/test_ingestion.py`: `test_failure_log_lines_also_carry_the_upload_tid` (AC7), `test_job_kpi_labels_carry_no_ids_or_tids` (AC9).
- `unit/library/test_sql_comment_usage.py`: `test_no_other_psycopg_statement_api_bypasses_sql` ×4, `test_only_the_sql_helper_calls_sql_comment` (AC8).

## Failures
None. One of my new assertions first expected HTTP `route` labels to start with `/api`. They are relative to `/api` by design (see the `_route_template` comment and the existing `test_telemetry.py`), so I corrected the test. It is not a product bug.

## Deviations from the plan (reviewed against AGENTS.md and docs/architecture.md)
| Deviation | Assessment |
|-----------|------------|
| `sql()` in `postgres/sql.py` instead of a private `_sql` per module; `bootstrap/migrations.py` imports it | Acceptable. It is one helper instead of three copies (DRY), and `bootstrap` may import adapters. The architecture tests pass. The AST test enforces it, and the tester's new test also checks that no module but `sql.py` builds the prefix. `LiteralString` is not enforced by mypy (the migration runner passes a `str` read from a file); this is documented and the content is trusted repository text. |
| `DuplicateDocumentError` on the port | Acceptable. It is part of the `DocumentRepository.save` contract (docstring), the fake raises it like Postgres, and it keeps `UniqueViolation` (psycopg) out of the application layer. |
| `ClaimedJob.app_tid: str \| None` | Acceptable. The column is nullable. `enqueue` always writes a tid, and the worker still binds one per job (a fresh one if NULL), as AGENTS.md requires. |
| `create_http_app(lifespan=...)` | Acceptable. It keeps `create_app(build_container(settings))` database-free (verified by `test_wiring.py` and the existing bootstrap tests). The sync `migrate_database` in the async lifespan only blocks during startup. |
| Crash recovery: `_restart()` requeues `parsing`/`indexing` documents (and `ready`/`failed`) | Acceptable. Status changes go only through aggregate methods (`mark_failed`, `requeue`), as AGENTS.md requires, and without it a reclaimed job raises `IllegalTransitionError`. Minor KISS note: requeuing `ready`/`failed` serves a re-index flow that is a phase 1 non-goal; it is harmless today because only a new upload enqueues a job. |
| `job_stale_after_s` + `stale_after_s` property, `max_upload_bytes` property, `GetDocumentFile` as its own use case, `architecture.md` cell edit | Acceptable; they follow the plan's intent. |

No deviation violates AGENTS.md or the architecture document.

## Gaps
- **Integration suite not run by the tester (25 tests).** No Postgres was reachable, and this run forbade `make dev-db` and `docker compose up`. So AC6 (SKIP LOCKED), the AC3 race against the real unique constraint, the AC8 recording-cursor check, cascade delete, stale reclaim and migration idempotency are verified only by code review plus the implementer's report (25 passed, 5 runs, throwaway Postgres 16, **not** the `pgvector/pgvector:pg17` image). **Before merge, a human should run `make dev-db` (with the stack's `db` stopped) and then `make test-integration`.**
- **Frontend vitest not run** (the sandbox blocks reading `frontend/.env`). This change touches no frontend code; typecheck passes.
- **`docker compose config` / `make up` not run.** AC11 is verified statically only. Image builds (including the large worker image) are unverified.
- Recommended extra integration test (not added, because it could not be run here): a deterministic SKIP LOCKED check. Hold a `SELECT ... FOR UPDATE` on job A in an open transaction, then assert that `claim_next()` on another connection returns job B without blocking (set `lock_timeout` so a regression fails instead of hanging). The current two-thread test proves it statistically, not deterministically.
- Known risk (the implementer listed it as a follow-up; it is not in the ACs): a job that crashes its worker is reclaimed forever, because `attempts > job_max_attempts` is checked only for caught failures. It must be capped before phase 2 (Docling OOM).
- Minor: the migration runner sends each file as one statement, so the `app_tid` comment prefixes the file's text once, not each statement inside it. The `FileTooLargeError` message reads "0 MB" for limits under 1 MiB (only reachable in tests, since `max_upload_mb` is an integer of at least 1).

(The verdict of the first run was PASS. The loop 1 re-test below has its own verdict and replaces it.)

## Loop 1 re-test

Scope: re-verify AC1 to AC11 after the loop 1 fixes (S1 PDFium lock, S3 cross-site guard, S4 `TrustedHostMiddleware`, S5 `fail_abandoned`, S6 fixed error messages), confirm the new tests really fail without their fix, and check that the Host check does not break the Vite dev server or the Docker nginx path. Production code was not changed. No `.env` file was opened. `make dev-db` and `docker compose up` were not run. Mutation checks ran on a throwaway copy of `backend/` in `/tmp` (deleted afterwards), so the repository was never edited.

### Gate commands and results
| Command | Result |
|---------|--------|
| `backend/.venv/bin/python -m ruff check .` | All checks passed |
| `backend/.venv/bin/python -m ruff format --check .` | 106 files already formatted |
| `backend/.venv/bin/python -m mypy .` | Success: no issues in 104 source files |
| `backend/.venv/bin/python -m pytest --cov --cov-fail-under=80` | **312 passed, 27 deselected** (integration); coverage **96.18%** (gate 80%) |
| `make ai-test` (outside the sandbox, because vitest needs `frontend/.env`) | green: ruff, mypy, pytest as above, frontend typecheck pass, frontend tests 6 passed. `frontend/tsconfig.tsbuildinfo` was rewritten by the run and restored with `git checkout`. |
| `make ai-check` | exit 0 (wrappers in sync) |
| Flakiness: `test_pdfium_inspector.py`, `test_documents_api.py`, `test_ingestion.py` run 5 times back to back | 80 passed each time |
| `pg_isready` / `nc -z 127.0.0.1 5432` | no response, so the integration suite was **not run** (see Gaps) |
| `pytest -m integration --collect-only` | 27 collected (25 before, 2 new for S5). A run without the database fails loudly with "PROCUREMENT_DATABASE_URL is not set" (no silent skip). |

### AC1 to AC11 after the fixes
| AC | Status | Evidence |
|----|--------|----------|
| AC1 | pass (unit); integration not run | `test_documents_api.py` upload 202 and read back, `test_upload.py`, `test_ingestion.py::test_job_walks_the_document_to_ready`, all green in the 312. The upload tests now go through the new Host and cross-site middleware with `base_url="http://localhost"`, so the happy path survives S3 and S4. |
| AC2 | pass (unit) | `test_rejected_uploads_return_a_clear_error_and_store_nothing` (7 cases) and the others, with the real `PdfiumInspector` now behind `PDFIUM_LOCK`; all green. |
| AC3 | pass (unit); race integration test not run | duplicate and concurrent-duplicate unit tests green. |
| AC4 | pass (unit) | delete and unknown-id tests green. `test_cross_site_delete_is_403_but_reads_are_not_blocked` shows the 403 guard does not block normal deletes (no browser headers). |
| AC5 | pass | list and file endpoint tests green. |
| AC6 | **not run** (needs Postgres) | The test is unchanged. The new `max_attempts` argument was added to its `PgJobQueue(...)` constructor calls (reviewed, it type-checks). The claim query now has `AND attempts < %s` and `FOR UPDATE SKIP LOCKED` is still present (read in `job_queue.py`). |
| AC7 | pass (unit); SQL half not run | tid binding tests green. The new `test_giving_up_binds_the_upload_tid_and_still_processes_the_next_job` extends this to the give-up path. |
| AC8 | pass (AST half); recording-cursor half not run | `test_sql_comment_usage.py` is green and covers the new `fail_abandoned` statement. |
| AC9 | pass | Label tests green. The give-up path counts `JOBS{kind=ingest, outcome=failure, error_type=WorkerStopped}`; no ids in labels. |
| AC10 | pass | filename tests green. |
| AC11 | pass (static) | `test_deployment_config.py` green. `docker compose config` and a real `compose up` not run (forbidden). |

### New loop 1 tests: do they fail without their fix?
Each mutation was applied to the `/tmp` copy, the relevant test files were run, then the file was restored (the restored copy passed again). "Killed" means at least one test failed.

| Fix | Mutation | Result |
|-----|----------|--------|
| S1 | `with PDFIUM_LOCK:` replaced by `contextlib.nullcontext()` in `PdfiumInspector.inspect` | **Killed**: `test_parallel_inspections_are_all_classified_correctly` and `test_inspect_waits_for_the_shared_pdfium_lock` both fail (the first with `CorruptPdfError` raised in worker threads, i.e. the PDFium corruption the security report reproduced). |
| S5 | `run_once` never calls `fail_abandoned` | **Killed**: 3 failures (`test_a_job_that_crashes_the_worker_every_time_is_given_up`, `test_giving_up_binds_the_upload_tid_and_still_processes_the_next_job`, `test_giving_up_a_deleted_document_only_counts_the_failure`); the document stays `parsing`. |
| S5 | `_give_up` does not save the document as failed | **Killed**: 2 failures. |
| S5 | `_give_up` counts the wrong KPI `error_type` | **Killed**: 1 failure. |
| S5 | `_give_up` runs without the job's `app_tid` bound | **Killed**: 1 failure (`repo.tids` assertion). |
| S3 | `is_cross_site` always returns False | **Killed**: 6 failures (all cross-site cases and the cross-site DELETE). |
| S3 | `Origin` never checked | **Killed**: 6 failures. |
| S3 | `Sec-Fetch-Site` without `Origin` allowed | **Killed**: `[cross-site-no-origin]`. |
| S3 | `same-origin` no longer passes (the nginx case) | **Killed**: `[nginx]` in `test_upload_from_the_app_itself_or_without_browser_headers_is_accepted`. |
| S3 | DELETE treated as a safe method | **Killed**: `test_cross_site_delete_is_403_but_reads_are_not_blocked`. |
| S3 | requests with no browser headers (curl) rejected | **Killed**: 28 failures, including `[no-headers]`. |
| S4 | `TrustedHostMiddleware` removed | **Killed**: 4 failures (`evil.example`, `evil.example:8080`, `localhost.evil.example`, `test_api_serves_only_the_configured_host_names`). |
| S4 | `allowed_hosts=["*"]` | **Killed**: the same 4 failures. |
| S4 | the `allowed_hosts` setting ignored | **Killed**: `[procurement.lan-200]` and `test_api_serves_only_the_configured_host_names`. |
| S5 (Postgres) | `claim_next` cap `attempts < max_attempts` and the `fail_abandoned` SQL | **Not mutation-tested**: only the two new integration tests (`test_abandoned_job_without_attempts_left_is_failed_not_reclaimed`, `test_crash_looping_job_ends_with_a_failed_document`) cover the SQL, and they need Postgres. I read the SQL: it matches the fake (reclaim only while `attempts < max_attempts`; give up when `attempts >= max_attempts`, both for stale `running` jobs, with `SKIP LOCKED`). |
| S6 | fixed messages | Covered by `test_document_error_is_a_fixed_message_never_the_exception_text` (5 error classes) in the green run; not mutation-tested. |

The S3 rule differs from the security report's literal wording (the implementer documents why: `same-origin` and `none` pass because behind nginx the app's own `Origin` is not in `cors_origins`). I agree with the reasoning, and tests pin both the allowed and rejected cases. Review of the rule against the report's exploit: a cross-site page cannot forge `Sec-Fetch-Site`, and a rebinding page (the only way to get `same-origin`) is stopped by the Host check.

### Host check against the frontend dev server and the Docker nginx path
Checked with a `TestClient` on `create_http_app` (`GET /api/health`, `Host` header set explicitly), plus a read of `frontend/nginx.conf`, `frontend/vite.config.ts`, `backend/Dockerfile` and `docker-compose.yml`:

| Caller | Host the API sees | Result |
|--------|-------------------|--------|
| Docker nginx (`proxy_set_header Host $host;`, which is the client's host name without a port) | `localhost` / `127.0.0.1` | 200 |
| Vite dev proxy (`/api` to `localhost:8000`, `changeOrigin` not set, so the browser's Host is forwarded) | `localhost:5173` / `127.0.0.1:5173` | 200 (Starlette ignores the port) |
| `HEALTHCHECK` in `backend/Dockerfile` (`http://127.0.0.1:8000/api/health`) | `127.0.0.1:8000` | 200 |
| Opening the app by a LAN name or IP that is not configured | `mybox.lan` | 400 |
| The same name with `PROCUREMENT_ALLOWED_HOSTS=["mybox.lan"]` | `mybox.lan` | 200 |
| A direct call to `api:8000` by service name (no caller does this today) | `api:8000` | 400 |

No other compose service calls the API by service name (the only `healthcheck` in `docker-compose.yml` is the database's). nginx is unchanged. The nginx path also passes the S3 guard because the browser sends `Sec-Fetch-Site: same-origin` (the `[nginx]` test case with `Origin: http://localhost:8080`).

Guidance for `allowed_hosts` is documented in three places: `backend/.env.example` (`PROCUREMENT_ALLOWED_HOSTS`, with "add the name or IP you open the app with"), the `bootstrap/http.py` module and function docstrings, and the `docs/codebase-guide.md` row for `http.py`. The README and the nginx config do not mention it; see Notes.

### Failures
None.

### Gaps
- **Integration suite not run** (27 tests, including the 2 new S5 tests): no Postgres on localhost:5432, and `make dev-db` and `docker compose up` were out of scope. AC6 (SKIP LOCKED), the AC3 race, the AC8 recording cursor, cascade delete, stale reclaim, migration idempotency and the S5 SQL are verified by review and by the implementer's earlier runs only (25 passed on a throwaway Postgres 16 before loop 1; the 2 new tests have never run). **Before merge, a human should run `make dev-db` (stack `db` stopped), then `make test-integration`.**
- `docker compose config` and a real `make up` (nginx in front of the API, worker image build) are unverified; the nginx and Vite paths were checked by code reading and header simulation, not by a live browser.
- The Pg `claim_next` and `fail_abandoned` SQL has no unit-level test (by design: adapters are thin and tested in integration).

### Notes (not blockers)
- Known and documented residuals from `02-implementation.md` remain accepted follow-ups: S2 (PDFium isolation, phase 2), S7 to S10, the non-atomic `fail_abandoned` plus document update, and IPv6 `[::1]` not being in `LOCAL_HOSTS`. The human still has to confirm the S2 acceptance for the security report.
- Suggest one sentence in the README (or a comment in `frontend/nginx.conf`) saying that opening the app by a LAN name or IP needs `PROCUREMENT_ALLOWED_HOSTS`, because the failure mode is a plain 400 from the API.

Verdict: PASS
