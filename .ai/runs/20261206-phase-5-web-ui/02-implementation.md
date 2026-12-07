# Implementation notes: 20261206-phase-5-web-ui

Branch `feat/phase-5-web-ui`. Nothing committed or pushed. Plan Steps 1 to 11 are done.

## Files changed
| File | Change |
|------|--------|
| `backend/src/procurement_app/library/domain/models.py` | `IndexingStep` enum; `Document.step`, `failed_stage`, `report_step()` (only while indexing), `stage` property; `mark_failed` records `failed_stage`; `start_parsing`/`start_indexing`/`mark_ready`/`requeue` clear `step`/`failed_stage` as planned |
| `backend/src/procurement_app/library/adapters/outbound/postgres/documents.py` | `step` and `failed_stage` written to and read from the existing `stage_progress` json (keys only when set; `{}` and unknown step values read as none). No migration |
| `backend/src/procurement_app/library/application/ingestion.py` | `_index` saves the step (`update`) before chunk, embed and store and returns the document; a vanished row raises `DocumentGoneError`; `_record_failure` calls `mark_failed` directly on active documents (only ready/failed are requeued first) so the stage is kept |
| `backend/src/procurement_app/library/application/documents.py` | `RetryDocument` and `DocumentNotRetryableError` |
| `backend/src/procurement_app/shared/kpis.py` | `RETRIES` (`procurement.documents.retries`, label `outcome`) |
| `backend/src/procurement_app/library/adapters/inbound/http.py` | `POST /api/documents/{id}/retry` (202, 404, 409); `DocumentOut.stage` and `failed_stage` (additive) |
| `backend/src/procurement_app/bootstrap/container.py`, `main.py` | Wire `retry_document` |
| `backend/tests/unit/library/test_document_lifecycle.py` | Stage, step, failed stage, requeue/restart clearing |
| `backend/tests/unit/library/test_ingestion.py` | Stage order, failed stage per step (chunking, embedding, storing), parse failure, failed re-index, delete between steps |
| `backend/tests/unit/library/test_ingestion_parsing.py` | `StatusRecordingRepo` now records parse-progress updates only (step updates are tracked separately); two existing assertions unchanged |
| `backend/tests/unit/library/test_retry.py` (new) | `RetryDocument`: success with the request tid and a new job, 404, not retryable (4 statuses), enqueue failure keeps the document failed, KPI |
| `backend/tests/unit/library/test_documents_api.py` | Retry route (202/404/409/queue down), `stage` and `failed_stage` in responses |
| `backend/tests/unit/test_wiring.py` | The retry route is mounted |
| `backend/tests/integration/test_pg_adapters.py` | Round trip of step and failed stage; old `{}` row and unknown step still load |
| `frontend/src/shared/{api.ts,api.test.ts}` | Moved from `src/`; `ApiError.detail` (string `detail` only), `describeError`; tests |
| `frontend/src/shared/{sse.ts,events.tsx,types.ts,testing.ts}` + `ui/{Button,Badge,ErrorText,HealthBadge}.tsx` | New shared layer; tests `sse.test.ts`, `events.test.tsx` |
| `frontend/src/config.ts`, `vite-env.d.ts`, `.env.example` | `pollIntervalMs` / `VITE_POLL_INTERVAL_MS` (default 1500) |
| `frontend/src/architecture.test.ts` | Boundary and rules test (pure `violations()` function, synthetic cases, real tree) |
| `frontend/src/features/library/**` | `api`, `useDocuments`, `LibraryPanel`, `UploadDropzone`, `DocumentActions`, `stages`, `IngestionTimeline`, `index.ts`; tests `stages.test.ts`, `LibraryPanel.test.tsx` |
| `frontend/src/features/viewer/**` | `PdfPage` (only react-pdf import), `PdfViewer`, `HighlightOverlay`, `geometry`, `index.ts`; tests `geometry.test.ts`, `PdfViewer.test.tsx` |
| `frontend/src/features/assistant/**` | `api`, `chatState`, `useChat`, `ChatPanel`, `AnswerView`, `CitationChip`, `index.ts`; tests `chatState.test.ts`, `ChatPanel.test.tsx` |
| `frontend/src/App.tsx`, `App.test.tsx`, `main.tsx`, `styles.css` | Shell (bus provider, header with `HealthBadge`, three panels), plain CSS, end-to-end flow test with `PdfPage` stubbed |
| `frontend/src/test-setup.ts`, `frontend/vite.config.ts` | Vitest setup file (React act environment, unmount after each test) |
| `docs/codebase-guide.md`, `docs/architecture.md` | Frontend file table, retry route, stage values, §3.4, §4.4 path fix, §5.2, §7 |
| `docs/verify/phase-5.md` (new) | Manual Chrome and Firefox checklist, all boxes unchecked |

## Steps done and verification
1. Domain: `uv run python -m pytest tests/unit/library/test_document_lifecycle.py -q`: 24 passed.
2. Postgres: ran the two relevant integration tests against a throwaway schema on the dev DB (started with `make dev-db`, stopped afterwards): pass. Later also `test_pg_adapters.py`, `test_api_flow.py`, `test_migrations.py`, `test_pg_indexing.py`: 41 passed. `db/migrations/` is unchanged.
3. Ingestion: `tests/unit/library`: 440 passed (after fixing three existing tests, see decisions).
4. Retry: `tests/unit tests/architecture`: all passed (included in the 625 below).
5. Shared frontend: `npm test -- shared`: 20 passed.
6. Architecture test: 8 passed (synthetic library-to-viewer import, shared-to-feature import, App-only, `fetch(`, `import.meta.env`, `dangerouslySetInnerHTML`).
7. Library: 23 passed. 8. Viewer: 16 passed. 9. Assistant: 26 passed.
10. Shell: `npm --prefix frontend run build` succeeds (92 modules; Vite warns that the main chunk is over 500 kB and ships `pdf.worker` as a separate 1 MB asset); `npm test`: 96 passed in 11 files.
11. Docs written. `make ai-test`: exit 0. ruff, ruff format and mypy clean (151 source files), pytest 625 passed, coverage 90.8% (gate 80%), frontend typecheck and 96 tests passed.

## Key decisions
- **Stage vs step.** `stage` is `step.value` only while `indexing` and a step is set; an `indexing` document that has not reported its first step shows `indexing`, which the timeline maps to "chunking active".
- **KPI stage names kept.** The `storing` step is reported inside the existing `index` measurement block, so a document deleted between embedding and storing is still counted as `index/cancelled` (an existing test pins this).
- **`_record_failure`.** Requeue is applied only to `ready`/`failed` documents; `parsing`, `indexing` and `queued` are failed directly. A failure that is retried is saved `queued` with `failed_stage` cleared, as the lifecycle prescribes.
- **Retry atomicity.** `RetryDocument` saves the requeued document, then enqueues; if the enqueue fails it saves the original failed document back and re-raises (a 500 through the existing handler). The KPI records `accepted`, `failure` (via `measured`) or `rejected` (unknown or not failed).
- **Timeline for unknown failure stage.** A failed document whose `failed_stage` is null (an old row) shows no stage as failed; the error text is still shown.
- **Viewer scroll and rendering.** Text and annotation layers are off (no pdf.js CSS, less surface); the highlight scrolls into view on citation click and after the page renders.
- **Test setup file.** Added `src/test-setup.ts` so React's act environment is set (the tests otherwise print "not configured to support act" warnings) and each test unmounts.
- **Existing tests touched.** Three tests in `test_ingestion_indexing.py` and `test_ingestion_parsing.py` broke only because step updates are now additional `update` calls; the first is fixed by the in-block step report above, the other two by making `StatusRecordingRepo` record parse-progress updates separately from step updates. No assertion was weakened.

## Deviations from plan
- **Viewer file handoff.** The plan said to pass `{data}` to react-pdf. I load the response with `res.blob()` and pass the `Blob` (memoized by state). Same `apiFetch` request (so app_tid is sent), but react-pdf reads a Blob afresh on each (re)mount, which avoids the detached-ArrayBuffer failure under React StrictMode that the plan listed as a risk.
- **`document:open` payload** has an optional `title` besides `documentId` (the viewer header needs a name for documents that are not selected, for example not yet ready).
- **`src/shared/testing.ts` and `src/test-setup.ts`** are additions (test helpers and Vitest setup), not in the plan's file list. `vite.config.ts` gained `setupFiles` for the latter.
- **`HealthBadge`** is in `shared/ui/` as planned; the old health text became a header badge, so the App tests assert the badge text, not a `role="alert"` paragraph.
- **Integration test for retry against Postgres** is not added (the plan names only the adapter round trip for Step 2); retry is covered with fakes and the HTTP layer.

## Not done
- AC17: the manual Chrome and Firefox run (checklist created in `docs/verify/phase-5.md`, unchecked, as instructed). The real overlay position at zoom, a rotated or landscape PDF, SSE through nginx, and pdf.js worker loading in a real browser are therefore only covered by stubbed-renderer tests.
- `make test-integration` was not run in full (it needs a model provider); only the Postgres-only integration files listed above.

## Fix loops
None yet.

## Follow-ups (out of scope)
- Code-split the PDF viewer (`React.lazy` of `PdfPage`) to cut the 667 kB main chunk; the plan did not ask for it.
- `frontend/tsconfig.tsbuildinfo` is tracked in git and changes on every `tsc -b`; it should be ignored and untracked (I restored it, so it is not in this diff).
- Phase 2b: add one `IndexingStep` value, one entry in `features/library/stages.ts` and one label.
- Rotated pages may misplace boxes if Docling's page frame differs from the rendered rotation (noted in the verify checklist, step 14).
- `docs/verify/phase-3.md` and `phase-4.md` and `.ai/runs/20261206-eval-llm-judge/` were already untracked before this run; they are not mine.
