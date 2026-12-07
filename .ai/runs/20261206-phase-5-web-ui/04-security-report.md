# Security report: 20261206-phase-5-web-ui

Verdict: PASS (no open Critical or High finding. `make ai-security` exits non-zero only because of the pre-existing semgrep finding S1, in a workflow file this branch does not touch.)

Scope: `git diff feat/phase3-4-chunking-assistant` on `feat/phase-5-web-ui`, plus the new untracked files: `frontend/src/features/**`, `frontend/src/shared/**`, `architecture.test.ts`, `styles.css`, `test-setup.ts`, `backend/tests/unit/library/test_retry.py` and `docs/verify/phase-5.md`. Nothing is committed yet. No `.env*` file (other than `.env.example`), `data/`, `backups/`, `secrets/` or `.ai/security-raw/` content was opened. Scanner details below come from re-runs that print only rule ids, paths and lines.

## Scanners
| Tool | Ran | Result |
|------|-----|--------|
| gitleaks (`make ai-security`, git history) | yes | ok, no leaks. It scans commits only, and this change is uncommitted, so see the next row |
| gitleaks `--no-git` on the changed dirs (`frontend/src`, `backend/src`, `backend/tests/unit`, `backend/tests/integration`, `docs`, `frontend/.env.example`, this run folder) | yes | no leaks found in any of them |
| bandit (backend, `-ll`, tests excluded) | yes | ok |
| pip-audit (from `uv.lock`, no dev, all extras) | yes | ok |
| npm audit (`--omit=dev --audit-level=high`) | yes | ok |
| semgrep `p/default` (whole repo) | yes | 5 findings, all `github-actions-mutable-action-tag` in `.github/workflows/ai-gates.yml` (lines 12, 18, 27, 35, 47). That file is unchanged since `4aa9f23`. See S1 |
| semgrep `p/default` (changed code only: `frontend/src`, `frontend/vite.config.ts`, `backend/src/procurement_app/{library,bootstrap,shared}`) | yes | 0 findings |
| govulncheck / gosec | no | Not applicable: no `go.mod` in this repo. (The shell's "Invalid or corrupt Go version" banner is local environment noise, not a scanner result.) |

`make ai-security` summary: gitleaks ok, bandit ok, pip-audit ok, semgrep FINDINGS (S1, pre-existing), npm-audit ok; exit code 2.

## Findings
| ID | Severity | Location | Issue | Exploit scenario | Fix | Status |
|----|----------|----------|-------|------------------|-----|--------|
| S1 | Low | `.github/workflows/ai-gates.yml:12,18,27,35,47` | GitHub Actions are referenced by mutable tag, not commit SHA (pre-existing, not in this diff) | If an upstream action tag is moved to malicious code, CI runs it with the workflow's token | Pin each `uses:` to a full commit SHA (with the tag in a comment) | open: needs a human decision (accept, or pin). Same item as in the Phase 3 and 4 reports |
| S2 | Info | `frontend/nginx.conf` (no `add_header`) | The web UI is served without a Content-Security-Policy or `frame-ancestors`/`X-Frame-Options` header (pre-existing). The app now renders untrusted PDFs and model output | Defence in depth only: no injection sink was found (see checklist). Without CSP, a future XSS bug would run unrestricted, and a framing page could clickjack Delete (the `window.confirm` prompt partly mitigates this) | Follow-up: add `Content-Security-Policy: default-src 'self'; script-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'` and check that the PDF worker and blob loading still work | open (follow-up, not blocking) |
| S3 | Info | `frontend/src/features/assistant/api.ts:43-45`, `AnswerView.tsx:55-61`, `frontend/src/shared/sse.ts:33-57` | The SSE client checks only that `final.text` and `final.kind` are strings. A `final` whose `citations` is not an array of objects would throw during render, and with no React error boundary the whole app goes blank. The SSE buffer also grows without limit until it sees `\n\n` | Not attacker-reachable: frames come from our same-origin backend, which builds citations server-side from stored passages (`qa/adapters/inbound/chat.py:78,94`), not from model text. A backend bug could blank the UI | Use `Array.isArray` guards for `citations`/`sources`/`bboxes` in `toEvent`, add an error boundary around the panels, and optionally cap the buffer size | open (robustness, not blocking) |
| S4 | Info | `frontend/src/features/library/api.ts:44,48`, `frontend/src/features/viewer/PdfViewer.tsx:61` | Document ids are put into URL paths without `encodeURIComponent` | The ids come from the backend (UUIDs from `GET /documents` and from server-built citations). A malformed id would at most send a same-origin request to another `/api` path, which the backend then validates (UUID path params give 422) | Wrap ids in `encodeURIComponent`, or check them against a UUID pattern | open (hardening, not blocking) |
| S5 | Info | `backend/src/procurement_app/library/application/documents.py:258-277` | Two concurrent retries of one failed document can both pass the `FAILED` check and enqueue two jobs (accepted in the plan) | No security impact: it only causes a duplicate, idempotent ingestion run. The UI disables the button while the request is pending | None needed now. If it ever matters, use a conditional `UPDATE ... WHERE status='failed'` | accepted in plan |
| FP1 | n/a | `frontend/dist/assets/*.js` | A bundle grep matched the strings `password`/`secret` | False positive: these are pdf.js's own encrypted-PDF handling (`PasswordException` and so on). No `VITE_*` names, keys or tokens are in the bundle | none | false positive |

## Manual review checklist
- [x] **Injection (SQL, exec, path).**
  - Backend: no new SQL text. `step`/`failed_stage` go into the existing `stage_progress` jsonb through psycopg `Jsonb` parameters. Unknown step values read back as `None` (`postgres/documents.py:74-85`).
  - No `subprocess`, `eval`, `pickle` or file paths built from input.
  - Frontend: no `dangerouslySetInnerHTML`, `innerHTML`, `eval`, `new Function`, `href`/`window.open` with data, or `target=`; the architecture test enforces the first.
  - Answer text, the draft, step labels, snippets (only in the `title` attribute), filenames, part-family titles, `error`, `failed_stage` and error details are all rendered as React text nodes or attributes (`AnswerView.tsx`, `CitationChip.tsx`, `LibraryPanel.tsx:91-117`, `UploadDropzone.tsx`, `ErrorText.tsx`).
  - The `[n]` marker split only turns digits into buttons. `final.kind` is used only in a `className` and `data-kind` attribute.
  - Bbox values pass through `clamp` (finite, `[0,1]`) before they become CSS percentages (`geometry.ts`).
- [x] **react-pdf / pdf.js.**
  - `PdfPage.tsx` is the only react-pdf import.
  - `isEvalSupported: false` (`PdfPage.tsx:14`).
  - The worker comes from the bundled `pdfjs-dist/build/pdf.worker.min.mjs` through `new URL(..., import.meta.url)`, so it is served same-origin (`PdfPage.tsx:7-10`), not from a CDN.
  - Text and annotation layers are off, so no PDF links or forms are rendered.
  - `pdfjs-dist` is 5.4.296, newer than the CVE-2024-4367 fix (4.2.67).
  - Bytes are loaded through `apiFetch` and passed as a `Blob`. pdf.js never fetches a URL itself.
- [x] **AuthN/AuthZ on new endpoints, ownership checks.**
  - `POST /api/documents/{id}/retry` (`library/adapters/inbound/http.py:201-208`) is on the same router as upload and delete, so it gets the same app-level guards:
    - `TrustedHostMiddleware`, which blocks DNS rebinding.
    - The cross-site middleware, because POST is not a safe method. A request from another site gets 403 before the handler runs.
    - The CORS allow-list, unchanged: methods GET/POST/DELETE, headers `Content-Type`/`X-App-Tid`/`traceparent`, no credentials.
  - There is no login, consistent with the existing routes (single user; the only published ports are `127.0.0.1:8080` web and `127.0.0.1:3000` Langfuse in compose). There is no ownership model, so IDOR does not apply.
  - The `UUID` path param rejects non-UUIDs with 422.
  - Status codes: 404 is the generic `document not found`, and 409 only for a document that is not `failed`. A double retry is S5.
- [x] **Secrets/PII in logs or responses.**
  - The 409 detail names only the current status, which `GET /documents/{id}` already returns.
  - If enqueue fails, the use case restores the failed document and re-raises. FastAPI's default handler returns a plain "Internal Server Error" (debug is off), so no traceback reaches the client.
  - The new KPI `documents.retries` has only the `outcome` label: no id or tid.
  - Frontend `ApiError.detail` takes only a string `detail` from the backend and never shows raw bodies or nginx pages.
  - The frontend sends only `X-App-Tid` and `traceparent` (from `crypto.getRandomValues`) plus `Content-Type`/`Accept`. It uses no `credentials`, `localStorage` or `sessionStorage`.
  - The bundle has no secrets:
    - `import.meta.env` appears only in `config.ts`, with three public `VITE_*` values. No `envPrefix` or `define` override exists, so `DEV_API_PROXY_TARGET` does not reach the bundle.
    - `frontend/.env.example` holds public values only and warns against secrets.
- [x] **Input limits and timeouts.**
  - The upload route is unchanged from Phase 1:
    - It reads `max_upload_bytes + 1` and returns 413.
    - PDF and encryption/page checks in `UploadDocument` return 400.
    - nginx `client_max_body_size 100m`.
  - The frontend `accept="application/pdf,.pdf"` is UX only; the server enforces the rules. Each file is uploaded on its own with its own app_tid.
  - The question box has `maxLength=2000`. History is capped at 20 turns × 4000 chars, the same limits the backend validates. Selection is capped at 20.
  - Polling runs only while documents are active, never overlaps (in-flight guard), and stops on unmount.
  - The chat stream is aborted on unmount, and nginx `proxy_read_timeout` bounds it. SSE buffer growth is noted in S3.
- [x] **Crypto and randomness.** app_tid and span ids use `crypto.getRandomValues`, and the all-zero trace id is rejected. No tokens or passwords are added.
- [x] **Framework config.**
  - CORS, Host and cross-site guards are unchanged.
  - No `DEBUG`.
  - The Vite dev proxy target is server-side only.
  - Bind addresses are unchanged (127.0.0.1).
  - No CSP header (S2, pre-existing).
- [x] **Concurrency.** The retry race is S5 and has no security impact. Step updates use `update`, so a deleted document is never re-created (`ingestion.py` `_report_step`).
- [x] **Dependencies.** No change to `frontend/package.json`, `package-lock.json`, `backend/pyproject.toml` or `uv.lock`. npm audit and pip-audit are clean.

## Accepted risks
- S5 (duplicate job on a concurrent retry): accepted in the approved plan, no security impact.
- S1: **not accepted** by this agent. The human must decide (accept or pin the actions). It is outside this diff, so it does not block this run's verdict, as in Phases 3 and 4.

Verdict: PASS
