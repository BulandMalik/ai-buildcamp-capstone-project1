# Plan: Phase 5, Web UI v1 (upload, timeline, chat with citations, PDF viewer, delete/retry)

- Run ID: 20261206-phase-5-web-ui
- Branch: feat/phase-5-web-ui (based on feat/phase3-4-chunking-assistant)
- Status: APPROVED (standing approval from the human, 2026-12-06, request: "I want to run all phases 5-8 in one go wihtout approvals")

## Goal
A single-user React UI where you can drop PDFs, watch each document's ingestion stages live, delete or retry it, ask streamed questions over the selected ready documents, and click a citation to open the PDF page with the cited box highlighted. The code is split into `features/{library,assistant,viewer}` with enforced boundaries.

## Non-goals
- Auth, multi-user, conversation persistence (Phase 8); diagram mode and region select (Phase 6).
- Figure enrichment and an "enriching figures" stage: Phase 2b is not in `ProcessNextJob` yet. Phase 2b adds one `IndexingStep` value and one UI label.
- Module Federation, split packages, a router library, markdown rendering of answers, an SSE stream for document status.
- Re-index of `ready` documents from the UI (the domain allows it; this run only retries `failed` documents).

## Open questions
None.

## Context (existing code to reuse)
- `backend/src/procurement_app/library/adapters/inbound/http.py`: `GET/POST/DELETE /api/documents`, `GET /{id}`, `/{id}/file`, `DocumentOut` (status, error, progress). **There is no retry route**, so this run adds one.
- `library/domain/models.py`: `Document` lifecycle (`requeue()` failed→queued) and `ParseProgress`.
- `library/application/documents.py`: the `UploadDocument` compensation pattern; `DeleteDocument` (reused as is).
- `library/application/ingestion.py`: `_index` runs the chunk, embed and index stages (KPI stage names); `_progress_saver` uses `documents.update` (it never re-creates a deleted row); `_record_failure` and `_restart`.
- `library/adapters/outbound/postgres/documents.py`: `stage_progress` jsonb already holds `{"stage","pages_done","pages_total"}` (`db/migrations/0002_parsing.sql` comment). **No migration needed.**
- `library/adapters/outbound/postgres/job_queue.py`: `enqueue(document_id, app_tid)`. `shared/telemetry.py`: `current_or_new_app_tid`.
- `qa/adapters/inbound/chat.py`: the SSE contract (below). `qa/domain/scope.py`: `REFUSAL_MESSAGE`, `NOT_FOUND_MESSAGE`, `GENERAL_PREFIX`.
- `bootstrap/http.py`: the cross-site guard passes same-origin POST/DELETE; CORS methods GET/POST/DELETE (enough).
- `frontend/src/api.ts` (`apiFetch`, `ApiError` with ref, `newAppTid`) and `api.test.ts`; `frontend/src/config.ts`; `vite-env.d.ts`; `frontend/.env.example`; `nginx.conf` (SSE buffering is already off); `scripts/ai/test.sh` (runs the frontend typecheck and tests in `make ai-test`).
- `backend/tests/fakes.py` (`FakeDocumentRepository`, `FakeJobQueue`, `RecordingTelemetry`), `tests/unit/library/test_documents_api.py`, `test_ingestion.py`, `test_document_lifecycle.py`.

## Design
**SSE contract the UI consumes** (`POST /api/chat`, body `{question, document_ids[1..20], history[<=20 {role, content<=4000}]}`; 422 before the stream on bad input). Frames are `event: <name>\ndata: <json>\n\n`:
- `step` `{"step": string}`: zero or more, before `final`.
- `token` `{"text": string}`: appended to the draft.
- `final` `{"kind": "cited"|"general"|"library"|"not_found"|"refused", "text", "citations": [{"marker", "document_id", "page", "bboxes": [[x0,y0,x1,y1]], "source": "text_layer"|"ocr"|"vision_model", "snippet"}], "sources": [{"marker", "document_id", "pages", "source", "section_path"}]}`: replaces the draft.
- `error` `{"message": string}`: the stream then ends. A stream that ends with neither `final` nor `error` is shown as an error.

**Backend (library context only, no migration):**
- Domain: add `IndexingStep(StrEnum)` = `chunking | embedding | storing`. `Document` gains `step: IndexingStep | None` and `failed_stage: str | None`. `report_step(step)` is allowed only while `indexing` (otherwise `IllegalTransitionError`). The `stage` property is `step.value` while indexing, else `status.value`. `mark_failed` records `failed_stage=self.stage`; `start_parsing`, `start_indexing` and `requeue` clear `step`/`failed_stage` as appropriate.
- Postgres adapter: write and read `step` and `failed_stage` in the existing `stage_progress` jsonb. An old `{}` row reads as no step and no failed stage.
- Ingestion: `_index` calls `documents.update(doc.report_step(...))` before chunk, embed and store; `False` raises `DocumentGoneError`. `_record_failure` calls `mark_failed` directly on an active (parsing/indexing) document, so the stage is kept; `_restart` is used only for non-active states.
- Retry: a `RetryDocument(documents, queue, telemetry)` use case. 404 if missing; `DocumentNotRetryableError` unless `failed`; `save(doc.requeue())`, then `queue.enqueue(id, current_or_new_app_tid())`. If enqueue fails, it saves the failed document back and re-raises. It records the new KPI `documents.retries` (`outcome`: accepted | rejected).
- New route `POST /api/documents/{id}/retry` returns 202 `DocumentOut`, 404, or 409. `DocumentOut` gains `stage` and `failed_stage` (additive). The route is wired in `bootstrap/container.py`.
- Rejected: per-stage timestamps or a `document_events` table (needs a migration, and polling already shows progression), and SSE for status (connection handling for no user gain).

**Frontend (no new runtime deps):**
- `src/shared/`
  - `api.ts`: moved from `src/api.ts`. `ApiError` also carries the backend `detail` string when there is one.
  - `sse.ts`: `readSse(res, onEvent)` uses a `body.getReader()` and `TextDecoder` (which handles chunk splits, CRLF and multi-line data).
  - `events.ts`: `createEventBus()` plus `EventBusProvider`/`useEventBus`, typed `EventMap`: `citation:open {documentId, page, bboxes, source}`, `document:open {documentId}`, `documents:selected {documents:{id,title}[]}` (replayed to late subscribers), `document:deleted {documentId}`.
  - `ui/` (Button, Badge, ErrorText showing "ref …", HealthBadge) and `types.ts` (`BBox`).
- `features/library/`
  - `api.ts` and `useDocuments` (polls `GET /documents` every `config.pollIntervalMs` while any document is queued/parsing/indexing, and stops when all are terminal).
  - `LibraryPanel` (list, checkbox selection of ready documents, max 20), `UploadDropzone` (drag-and-drop plus file input, one app_tid per file, duplicate notice), `DocumentActions` (delete with confirm, retry when failed).
  - `stages.ts` (pure `timeline(doc)`: queued → parsing (x/y pages) → chunking → embedding → storing → ready; done/active/pending/failed) and `IngestionTimeline`.
- `features/assistant/`
  - `api.ts` (`streamChat` via `apiFetch` + `readSse`) and `useChat` (a reducer: steps, draft, final, error, history).
  - `ChatPanel`, `AnswerView` (`data-kind` class per kind with a visible label; refused shows the final text, which is the scope message, with an "Out of scope" label; `[n]` markers become chips).
  - `CitationChip` (title from `documents:selected`, page, "approximate" for `vision_model`; clicking emits `citation:open`). Answer text is rendered as text, never HTML.
- `features/viewer/`
  - `PdfPage.tsx`: the only react-pdf import, worker URL, `isEvalSupported: false`.
  - `PdfViewer`: loads bytes with `apiFetch(/documents/{id}/file)` and passes `{data}` to react-pdf, so app_tid is sent. Single-page view with prev/next and zoom. On `citation:open` it switches document and page and scrolls the highlight into view; on `document:deleted` it closes the document.
  - `geometry.ts`: `bboxToPercentStyle`. `HighlightOverlay` draws absolute `%` boxes inside the page wrapper, so position does not depend on zoom.
- Each feature exposes only `index.ts`. `App.tsx` provides the bus and lays out sidebar | chat | viewer. `config.ts` adds `pollIntervalMs` (`VITE_POLL_INTERVAL_MS`, default 1500). Plain CSS in `src/styles.css`.
- Boundary check `src/architecture.test.ts` (Vitest, so `npm test`, `make ai-test` and CI fail):
  - no `features/A` file imports `features/B`;
  - `shared` imports no feature;
  - only `App.tsx` imports features, and only their `index.ts`;
  - `fetch(` appears only in `shared/api.ts`;
  - `import.meta.env` appears only in `config.ts`.
- Rejected: ESLint with `eslint-plugin-boundaries` (a new toolchain for one rule; can be added later); rendering every page (heavy on 1,000-page PDFs without virtualization).

## Steps
1. Domain stage, step and failed stage. Files: `library/domain/models.py`, `tests/unit/library/test_document_lifecycle.py`. Verify: `cd backend && uv run pytest tests/unit/library/test_document_lifecycle.py -q`
2. Persist step and failed_stage in `stage_progress`. Files: `library/adapters/outbound/postgres/documents.py`, `tests/integration/` (round-trip, old `{}` rows). Verify: `make test-integration` (stack up)
3. Ingestion reports steps and keeps the failed stage. Files: `library/application/ingestion.py`, `tests/unit/library/test_ingestion.py`. Verify: `cd backend && uv run pytest tests/unit/library -q`
4. Retry use case, KPI, route, `DocumentOut.stage`/`failed_stage`, wiring. Files: `library/application/documents.py`, `shared/kpis.py`, `library/adapters/inbound/http.py`, `bootstrap/container.py`, `tests/unit/library/test_upload.py` (or a new `test_retry.py`), `test_documents_api.py`, `tests/unit/test_wiring.py`. Verify: `cd backend && uv run pytest tests/unit tests/architecture -q`
5. Shared frontend: move `api.ts` (and its test) to `shared/`, add `detail`, `sse.ts`, `events.ts`, `ui/`, the `config.ts` poll interval, `vite-env.d.ts`, `frontend/.env.example`. Verify: `npm --prefix frontend test -- shared`
6. Boundary and rules test. Files: `frontend/src/architecture.test.ts`. Verify: `npm --prefix frontend test -- architecture`
7. Library feature (list, polling, upload, timeline, delete, retry, tests). Files: `frontend/src/features/library/**`. Verify: `npm --prefix frontend test -- library`
8. Viewer feature (react-pdf wrapper, overlay, geometry, bus handling, tests with `PdfPage` stubbed). Files: `frontend/src/features/viewer/**`. Verify: `npm --prefix frontend test -- viewer`
9. Assistant feature (stream, reducer, answer kinds, chips, tests with a stubbed SSE `Response`). Files: `frontend/src/features/assistant/**`. Verify: `npm --prefix frontend test -- assistant`
10. Shell and styles. Files: `frontend/src/App.tsx`, `App.test.tsx`, `main.tsx`, `styles.css`. Verify: `npm --prefix frontend run build && npm --prefix frontend test`
11. Docs. Files: `docs/codebase-guide.md` (frontend files, retry route, stages), `docs/architecture.md` §5.2 and §7 (retry route, stage values), new `docs/verify/phase-5.md` (manual Chrome and Firefox checklist). Verify: `make ai-test`

## Acceptance criteria
- [ ] AC1: Clicking a citation chip opens the viewer on that document and page, and each bbox overlay is within 1% of `bbox × rendered page size` at zoom 0.5, 1, 1.5 and 2.
- [ ] AC2: Ingestion status updates without reload. The list re-polls at `pollIntervalMs` while any document is queued/parsing/indexing, shows the new status, and stops polling when all are ready/failed.
- [ ] AC3: A failed document shows its `error` text and a Retry action. Ready documents do not show Retry.
- [ ] AC4: The timeline shows stage progression. Successive polls (queued → parsing 3/16 → chunking → embedding → storing → ready) render the right done/active/pending states, and a document that failed at `embedding` shows earlier stages done, embedding failed, and later stages pending.
- [ ] AC5: Backend stage progression. During ingestion, `GET /api/documents/{id}` reports `stage` queued → parsing → chunking → embedding → storing → ready. A failure stores `failed_stage`, an old `{}` `stage_progress` row still loads, and no file is added to `db/migrations/`.
- [ ] AC6: Delete works from the UI. After confirmation it sends `DELETE /api/documents/{id}` via `apiFetch`; the row disappears, `document:deleted` closes it in the viewer, and the selection drops it.
- [ ] AC7: Retry works from the UI. It sends `POST /api/documents/{id}/retry`; the row shows `queued` and polling resumes. The button is disabled while the request is pending.
- [ ] AC8: Retry backend. On a failed document it returns 202, `status=queued`, `error` null, one new job carrying the request's app_tid, through `Document.requeue()`. An unknown id returns 404 and a non-failed document returns 409. If enqueue fails, the document stays failed. `documents.retries` is recorded (`RecordingTelemetry`).
- [ ] AC9: Upload. Dropping a PDF or choosing one sends a multipart POST via `apiFetch`, and the new document appears queued. A 400/413 shows the backend message with "ref <app_tid>", and a duplicate shows "already uploaded".
- [ ] AC10: SSE steps are shown before final. Step labels render in order while streaming, tokens append to the draft, `final` replaces the draft text, `error` shows the message with ref, and a stream that ends without `final` shows an error. Input is disabled while streaming.
- [ ] AC11: Answer kinds are styled. `cited`, `general`, `library`, `not_found` and `refused` each render with a distinct class and a visible label.
- [ ] AC12: A refusal shows the scope message. A `refused` final renders its text (the backend `REFUSAL_MESSAGE`) with the "Out of scope" label and no citation chips.
- [ ] AC13: Citation chips show the document title and page. `vision_model` sources are labelled "approximate", and `[n]` markers in the text are clickable.
- [ ] AC14: The cross-feature import check fails the build. `architecture.test.ts` fails on a synthetic `features/library` file importing `features/viewer` and on `shared` importing a feature, and passes on the real tree. It runs in `npm test`, and so in `make ai-test` and CI.
- [ ] AC15: All backend calls go through `apiFetch`. No `fetch(` exists outside `shared/api.ts` and no `import.meta.env` outside `config.ts` (test). The PDF file request, the chat stream and the upload each carry `X-App-Tid` and `traceparent`.
- [ ] AC16: `App.tsx` imports only `shared/` and the features' `index.ts`, and holds no feature state.
- [ ] AC17: It works in current Chrome and Firefox. The `docs/verify/phase-5.md` checklist (upload, live timeline, delete, retry, streamed answer, citation highlight at two zoom levels) is run in both browsers.
- [ ] AC18: `make ai-test` is green: ruff, mypy, pytest (including `tests/architecture/`), frontend typecheck and tests, and `npm --prefix frontend run build`.

## Edge cases and risks
- **Empty or nil input:**
  - No documents: an empty-state hint.
  - No ready selection: chat is disabled with a hint.
  - Blank question: not sent.
  - Selection is capped at 20, which is the `POST /api/chat` limit.
  - Non-PDF drops: the server's 400 message is shown.
- **Concurrency:**
  - A double retry is guarded by the disabled button. Two racing requests could enqueue two jobs; the second re-runs an idempotent ingestion, which is safe. A conditional SQL update was rejected (KISS).
  - Delete during ingestion is already handled (`DocumentGoneError`). Step updates use `update`, not `save`, so a deleted row is never re-created.
  - Fast stages may be skipped between polls; the timeline marks earlier stages done.
- **DB migration and rollback:**
  - No migration: new keys live in the existing `stage_progress` jsonb.
  - Rollback is a code revert. Old code ignores the extra keys, because `_progress_from_json` reads only the page keys.
- **Backwards compatibility:**
  - `DocumentOut` fields and the retry route are additive. The SSE contract is unchanged.
  - `src/api.ts` moves to `src/shared/api.ts`; imports and docs are updated.
- **AuthZ:**
  - Single-user, no auth, as before. Ports bind to 127.0.0.1.
  - The retry POST passes the existing same-origin guard in `bootstrap/http.py`.
- **Security:**
  - Answer text, snippets and filenames are rendered as text (no `dangerouslySetInnerHTML`); a PDF can contain injected text.
  - pdf.js runs with `isEvalSupported: false`.
  - No secrets in `frontend/.env`.
- **Viewer:**
  - react-pdf's `pdfjs-dist` worker version must match the main library: import the worker from the same package.
  - The ArrayBuffer is detached when handed to the worker, so the file object is memoized.
  - Rotated or landscape pages may misplace boxes if Docling's page frame differs from the rendered rotation. This is checked by hand in the verify doc and noted, not fixed, here.
  - A 100 MB PDF is held in memory once.
- **Timeouts:** the chat stream can run up to nginx's 300 s `proxy_read_timeout`, and unmount aborts it through `AbortController`. Polling stops on unmount, and errors back off to the same interval.
