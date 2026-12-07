# Test report: 20261206-phase-5-web-ui

Verdict: PASS (AC17 is not verified; it is a manual step for the human, see Gaps)

Branch `feat/phase-5-web-ui`. No production code changed. No tests added: every AC except AC17 already has at least one test, so none was missing.

## Acceptance criteria coverage
Paths: `BE` = `backend/tests/`, `FE` = `frontend/src/`.

| AC | Test(s) | Result |
|----|---------|--------|
| AC1 | `FE features/viewer/PdfViewer.test.tsx`: `a citation opens that document and page, loading the file with the app_tid headers`; `the highlight is within 1% of bbox x page size at zoom %s` (test.each 0.5, 1, 1.5, 2); `a second citation switches document and page`. `features/viewer/geometry.test.ts`: `a normalized box becomes percentages of the page`, `out-of-range, reversed and non-finite values are clamped into the page`. `features/assistant/ChatPanel.test.tsx`: `citation chips ... [n] markers are clickable`. `App.test.tsx`: `select a document, ask, click the citation: the viewer opens that page with the box` | pass (renderer stubbed, see Gaps) |
| AC2 | `FE features/library/LibraryPanel.test.tsx`: `the list re-polls while a document is in progress and stops when all are terminal`; `an all-terminal library is read once and never polled` | pass |
| AC3 | `LibraryPanel.test.tsx`: `a document that failed at embedding shows its stage, error and a Retry action`; `a ready document has no Retry action and no timeline` | pass |
| AC4 | `FE features/library/stages.test.ts`: `successive polls walk the timeline from queued to ready`; `a document that failed at embedding shows earlier stages done and later ones pending`; `an indexing document that has not reported a step is about to chunk`; `a failure without a known stage marks nothing as failed`; `page progress is only shown while parsing` | pass |
| AC5 | `BE unit/library/test_ingestion.py`: `test_the_stage_goes_through_every_step_in_order`, `test_a_failure_keeps_the_stage_it_happened_in[chunking/embedding/storing]`, `test_a_parse_failure_records_parsing_as_the_failed_stage`, `test_a_failed_reindex_of_a_ready_document_records_its_stage`. `unit/library/test_document_lifecycle.py`: `test_stage_is_the_status_except_for_the_indexing_step`, `test_failure_records_the_stage_it_happened_in`, `test_requeue_and_restart_clear_step_and_failed_stage`. `unit/library/test_documents_api.py`: `test_a_document_reports_its_stage_and_where_it_failed`. `integration/test_pg_adapters.py`: `test_indexing_step_and_failed_stage_round_trip_and_old_rows_still_load` (old `{}` row; not run by me, see Gaps). No migration: `git diff feat/phase3-4-chunking-assistant -- db/` is empty and `db/` has no new or untracked files | pass |
| AC6 | `LibraryPanel.test.tsx`: `Delete asks first, then sends DELETE, removes the row, drops the selection and tells the viewer`. `PdfViewer.test.tsx`: `deleting the open document closes the viewer, other deletions do not` | pass |
| AC7 | `LibraryPanel.test.tsx`: `Retry posts to the retry route, shows queued, disables the button meanwhile and resumes polling`; `a failed retry shows the backend message with its ref` | pass |
| AC8 | `BE unit/library/test_retry.py`: `test_a_failed_document_is_requeued_with_a_new_job_carrying_the_request_tid` (KPI `accepted`), `test_an_unknown_document_is_not_found_and_counted_as_rejected`, `test_only_a_failed_document_can_be_retried` (4 statuses), `test_when_the_job_cannot_be_enqueued_the_document_stays_failed`. `unit/library/test_documents_api.py`: `test_retry_requeues_a_failed_document_with_a_new_job_for_the_request_tid` (202, queued, error null, job app_tid, KPI), `test_retry_of_a_document_that_has_not_failed_is_409`, `test_retry_when_the_queue_is_down_keeps_the_document_failed`, `test_unknown_id_is_404_everywhere` (includes the retry route). `unit/test_wiring.py`: `test_documents_routes_are_mounted` | pass |
| AC9 | `LibraryPanel.test.tsx`: `choosing a file sends a multipart POST with app_tid and shows the new document queued`; `dropping a file uploads it`; `a rejected upload shows the backend message with its ref`; `a too-large upload (413) shows the backend message`; `a duplicate upload says it was already uploaded and does not add a second row` | pass |
| AC10 | `FE features/assistant/ChatPanel.test.tsx`: `steps show in order, tokens append to the draft, final replaces it, and input is locked meanwhile`; `frames split across chunks still render`; `an error event shows its message with the ref`; `a stream that ends without a final answer shows an error`; `a rejected request (422 before the stream) shows an error with the ref`; `leaving the page aborts a running stream`. `features/assistant/chatState.test.ts` (7 reducer tests). `shared/sse.test.ts` (8 parser tests) | pass |
| AC11 | `ChatPanel.test.tsx`: parametrized per-kind test (class `answer-<kind>` plus visible label for cited, general, library, not_found, refused); `the five kinds have five different labels` | pass |
| AC12 | `ChatPanel.test.tsx`: `a refusal shows the scope message with the Out of scope label and no citation chips` | pass |
| AC13 | `ChatPanel.test.tsx`: `citation chips show the document title and page, and [n] markers are clickable`; `a vision_model citation is labelled approximate`; `answer text is shown as text, never as HTML`. `PdfViewer.test.tsx`: `vision-model citations are labelled approximate` | pass |
| AC14 | `FE architecture.test.ts`: `a feature importing another feature is reported` (library to viewer), `shared importing a feature is reported`, `the real source tree follows the rules`, `a feature may import its own files and shared`. It runs inside `npm test`, which `make ai-test` calls | pass |
| AC15 | `architecture.test.ts`: `fetch( is only allowed in shared/api.ts`, `import.meta.env is only allowed in config.ts`. Headers: `PdfViewer.test.tsx` (file request: `X-App-Tid` 32 hex and `traceparent`), `ChatPanel.test.tsx` (chat POST: `X-App-Tid`, `traceparent` contains it), `LibraryPanel.test.tsx` (upload POST: same), `shared/api.test.ts`: `every request carries the same app_tid in both headers`. Manual grep, see below | pass |
| AC16 | `architecture.test.ts`: `only App.tsx imports features, and only their index`. Manual check: `App.tsx` imports only `./config`, `./features/{assistant,library,viewer}` (index) and `./shared/*`; no feature state in it. `App.test.tsx` covers the shell | pass |
| AC17 | Chrome and Firefox manual run of `docs/verify/phase-5.md` | not verified (manual) |
| AC18 | `make ai-test` exit 0; `npm --prefix frontend run build` succeeds (see below) | pass |

## Edge cases covered
- Empty library hint, no selection disables chat with a hint, blank question not sent, selection capped at 20 (`LibraryPanel.test.tsx`, `ChatPanel.test.tsx`).
- Non-PDF (400) and too-large (413) uploads show the backend message with ref; duplicate upload shows no second row.
- Retry: unknown (404), not failed (409, four statuses), enqueue failure keeps the document failed, button disabled while pending, polling resumes.
- Delete during ingestion and delete between steps (`test_ingestion.py`); step updates use `update`, so a deleted row is never recreated.
- Old `stage_progress` `{}` row and an unknown step value still load (integration test).
- Stream: frames split across chunks, multi-byte split, CRLF, no `final`, error event, 422 before the stream, abort on unmount, history cap of 20.
- Viewer: page beyond the end clamped, file load error shows ref, clamped or non-finite bboxes, zoom 0.5 to 2.
- Answer text is rendered as text; the architecture test rejects `dangerouslySetInnerHTML`.

## Command output (summary)
```
make ai-test                               exit 0
  ruff, ruff format, mypy                  clean
  pytest                                   625 passed, 53 deselected (integration), 1 warning
  coverage                                 90.81% (gate 80%)
  frontend typecheck                       clean
  frontend vitest                          11 files, 96 tests passed

npm --prefix frontend test                 11 files, 96 passed
npm --prefix frontend run build            OK, 92 modules. Warning only: index chunk 667 kB (>500 kB);
                                           pdf.worker 1,046 kB as a separate asset
```
Note: the build had to run outside the sandbox because Vite reads `frontend/.env` itself. I did not open or print that file.

## Architecture checks
- Cross-feature imports: none (rg over `features/` and `shared/`, plus `architecture.test.ts` green on the real tree).
- `fetch(` outside `shared/api.ts`: none in non-test files (the only hits are in `shared/api.ts`, including two comments).
- `import.meta.env` outside `config.ts`: none.
- `App.tsx` imports: `config`, three feature `index.ts` files, `shared/events`, `shared/ui/HealthBadge`.
- `db/migrations/`: no file added or changed against `feat/phase3-4-chunking-assistant` (`0003_chunks_vectors.sql` appears in `main...HEAD` only because it belongs to the base branch).

## Failures
None.

## Gaps
- **AC17 not verified (manual).** Known manual step for the human: run `docs/verify/phase-5.md` in current Chrome and Firefox (upload, live timeline, delete, retry, streamed answer, citation highlight at two zoom levels). The real overlay position at zoom, rotated or landscape PDFs, SSE through nginx and pdf.js worker loading are covered only by stubbed-renderer tests.
- The Postgres round-trip test (`test_pg_adapters.py`) and `make test-integration` were not run by me (they need a database). The implementer reports 41 Postgres-only integration tests passing. Retry has no Postgres integration test (the plan did not ask for one); it is covered with fakes and the HTTP layer.
- No test for two concurrent retry requests (the plan accepts this: a second job re-runs an idempotent ingestion).
- Unrelated: Vite warns about a 667 kB main chunk (code-splitting is a listed follow-up).

Verdict: PASS
