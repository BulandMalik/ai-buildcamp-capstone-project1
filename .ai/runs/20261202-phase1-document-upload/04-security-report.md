# Security report: 20261202-phase1-document-upload

Branch `feat/phase1-document-upload`, uncommitted diff plus untracked files reviewed
(`backend/src`, `db/migrations`, `docker-compose.yml`, `Makefile`, `backend/.env.example`,
`.ai/runs/`). Frontend code is not touched. Production code was not modified. No `.env`
file and no `.ai/security-raw/` file was opened.

## Scanners
`make ai-security` was run first. Inside the agent sandbox every scanner reported
"FINDINGS", but each one was a write failure (`Operation not permitted` on
`.ai/security-raw/<tool>.txt`, which the sandbox denies), not a finding. Each scanner was
then run directly with output to the terminal, limited to the changed paths so no `.env`
file was scanned.

| Tool | Ran | Result |
|------|-----|--------|
| gitleaks 8.30.1 | yes | `detect --redact` on git history (2 commits): no leaks. `dir --redact` on every changed path (`backend/src`, `backend/tests`, `db`, `docker-compose.yml`, `Makefile`, `backend/.env.example`, `docs`, this run folder): no leaks. |
| bandit (backend venv) | yes | `-r backend/src -ll`: 0 medium/high issues. All severities: 6 Low `B101 assert` in files that this change does not touch (`model_endpoints.py`, `observability.py`, `langgraph_assistant.py`, `llm_scope_classifier.py`), not a finding for this run. |
| pip-audit (backend venv) | yes | On the `uv export --frozen --no-dev --all-extras` lock export: "No known vulnerabilities found". `pyproject.toml` and `uv.lock` are unchanged by this branch. |
| semgrep (p/default, 324 rules) | yes | 0 findings on `backend/src`, `db`, `docker-compose.yml`, `Makefile`. Semgrep skips untracked files by default, so the 16 new untracked `.py`/`.sql` files were scanned again explicitly: 0 findings. |
| npm audit | yes | `--audit-level=high --omit=dev`: 0 vulnerabilities. Frontend dependencies unchanged. |
| govulncheck | no | Not installed; not applicable (no `go.mod`). |
| gosec | no | Not installed; not applicable (no `go.mod`). |

## Findings
| ID | Severity | Location | Issue | Exploit scenario | Fix | Status |
|----|----------|----------|-------|------------------|-----|--------|
| S1 | **High** | `backend/src/procurement_app/library/adapters/outbound/pdfium/inspector.py:21-38`, reached from `library/adapters/inbound/http.py:64-70` | PDFium is not thread-safe (stated in the pypdfium2 5.15.2 docs, "Incompatibility with Threading"), but `upload_document` is a sync `def` endpoint, so FastAPI runs it in a thread pool of up to 40 threads. Concurrent uploads call `pdfium.PdfDocument`, `FPDF_GetSecurityHandlerRevision` and `len()` at the same time on untrusted bytes, with no lock. | A few concurrent uploads (the user uploading several datasheets at once, or a cross-site page, see S3) corrupt PDFium's process-global state. Reproduced locally (see Evidence): with 32 threads, about 98% of valid PDFs were rejected as `CorruptPdfError`, and encrypted and corrupt files were misclassified. **After one such burst, every later upload in that API process is rejected, even sequentially, until the process restarts** (a lasting denial of service). It is also memory-unsafe native code handling attacker-controlled input. | Serialize every PDFium call in the process with one shared `threading.Lock`. PDFium state is process-global, so the lock must be shared by every PDFium user (the inspector now, the page renderer later), for example a lock created in `bootstrap` and passed to `PdfiumInspector.__init__`, or one module-level lock in the `pdfium` adapter package. Hold it around open, inspect and close. Add a regression test: about 32 threads inspecting a mix of valid, encrypted and corrupt PDFs, asserting every result is classified correctly. Verified: with a lock, 1,200 concurrent inspections in a fresh process were all classified correctly. | open |
| S2 | Medium | `pdfium/inspector.py:23` | Untrusted PDFs are parsed by native PDFium inside the API process with no time limit, memory limit or process isolation. | A crafted PDF (deep page tree, huge xref or object streams, or a future PDFium memory bug) can hang an API worker thread, use a lot of memory, or crash the whole API process. | Before phase 2, run the inspection in a short-lived subprocess (or a one-process pool) with a timeout and memory `rlimit`, or move it into the sandboxed worker and validate only the magic bytes and size in the API. The approved plan accepts this risk for phase 1 ("Malicious PDFs are opened only through pdfium, in the API, for the page count"); a human should confirm the acceptance in this report. | open (design risk noted in the approved plan) |
| S3 | Medium | `backend/src/procurement_app/bootstrap/http.py:86-92`, `library/adapters/inbound/http.py:64` | Cross-site request forgery on upload. `multipart/form-data` POST is a CORS "simple request", so browsers send it without a preflight. CORS hides the response from the attacker but does not block the request. There is no Origin, `Sec-Fetch-Site` or custom-header check. (DELETE needs a preflight, so it is protected.) | Any website the user visits can make the browser POST files to `http://127.0.0.1:8080/api/documents`. That plants arbitrary PDFs in the library, sends hostile PDFs to PDFium (S2), and with a few parallel requests triggers S1. Newer Chrome versions may show a local-network-access prompt; other browsers may not. | Reject state-changing requests (`POST`, `DELETE`) whose `Origin` is present and not in `cors_origins`, or whose `Sec-Fetch-Site` is `cross-site`. Alternatively, require a custom header (the web client already sends `X-App-Tid` through `apiFetch`), which forces a preflight that CORS then rejects. | open |
| S4 | Medium | `bootstrap/http.py:64` (no Host validation); `frontend/nginx.conf:1-15` (no `server_name`, forwards `Host $host`) | DNS rebinding. Neither nginx nor the API checks the `Host` header. Before this change the API only had `/health`. Now it serves the list of documents, the files (datasheets that may be under NDA) and deletion. | An attacker page whose domain rebinds to 127.0.0.1 becomes same-origin with the app. It can then read `GET /api/documents`, download every PDF through `/file`, and delete documents. | Add `TrustedHostMiddleware` with a setting such as `allowed_hosts` (default `localhost`, `127.0.0.1`, `api`), and/or have nginx accept only the expected `server_name` (with a `default_server` block returning 444). | open |
| S5 | Low | `library/application/ingestion.py:79-94`, `adapters/outbound/postgres/job_queue.py:36-51` | No cap on reclaiming crashed jobs. A job whose worker dies is reclaimed after `stale_after_s`, and `attempts` keeps growing, but `attempts > job_max_attempts` is only checked for failures the worker catches. A row with a malformed `app_tid` (`bind_app_tid` raises) is stuck the same way. | A PDF that crashes the worker (Docling OOM in phase 2) crash-loops it forever: denial of service for the whole queue. Phase 1's worker does no parsing, so it cannot be triggered today. | In `claim_next`, mark jobs `failed` when `attempts >= max_attempts` instead of handing them out (or check right after the claim, before processing). Treat an invalid `app_tid` as NULL and bind a fresh one. Must be done before phase 2. | open (implementer follow-up) |
| S6 | Low | `ingestion.py:80`, `library/adapters/inbound/http.py:34,44` | Raw exception text (`f"{type(exc).__name__}: {exc}"`) is stored in `documents.error` and returned to clients in `DocumentOut.error`. | In phase 2, parser or database errors can expose internal paths, SQL fragments or library details to the browser. Today only database or transition errors can land here. | Store a short, user-safe message per error type in `documents.error`, keep the full text only in logs and `jobs.last_error`. | open |
| S7 | Low | `library/adapters/inbound/http.py:64-68`; Starlette multipart parsing | The upload reads at most `max_bytes + 1` into memory, but Starlette first spools the whole multipart body to a temporary file with no limit of its own. Up to 40 uploads can run at once (about 100 MB in memory each, plus PDFium). | When uvicorn is reached directly (`make dev-api`, or if `api` ever publishes a port), a client can fill the disk or memory with huge or parallel bodies. In compose, nginx `client_max_body_size 100m` caps each body and the API has no published port. | Keep nginx as the only way in. Optionally reject early on `Content-Length > max_upload_bytes + 64 KiB` in the router, and limit concurrent uploads (a semaphore, which S1's lock partly provides). | open |
| S8 | Low | `adapters/outbound/postgres/documents.py:98-106`, `inbound/http.py:79-81` | `GET /api/documents` returns every row with no pagination or limit. | With a large library the response and memory use grow without bound. This is minor for a single-user app. | Add `limit` (default 100, maximum 500) and `offset` or a keyset cursor before the library UI (phase 5). | open |
| S9 | Low | `postgres/job_queue.py:53-66` | `complete` and `fail` update by `job_id` only, with no fencing on `attempts` or `locked_at`. | A worker that was only slow (not dead) past `stale_after_s` can mark done, or fail, a job that another worker has since reclaimed. This is a correctness issue rather than an attack. | Add `AND attempts = %s` (the claimed attempt) to `complete` and `fail`, and treat zero updated rows as "lost the job". | open |
| S10 | Info | `bootstrap/migrations.py:41` | `pg_advisory_lock` waits forever (no `lock_timeout`). Migrations run as the app's database user, which therefore needs DDL rights. `sql(script)` passes a non-literal string (trusted repository file). | A process that hangs while holding the lock blocks the startup of the API and worker. | Optionally `SET lock_timeout` before the advisory lock, or use `pg_try_advisory_lock` with retries. Later, a separate migration role. | open (informational) |
| S11 | Info | `library/adapters/inbound/http.py:97-104` | The file endpoint sends `application/pdf`, `Content-Disposition: inline` (Starlette percent-encodes non-token names into `filename*=`; `display_filename` already removes control characters, so there is no header injection) and `X-Content-Type-Options: nosniff`. | None found. | Optional defense in depth: `Content-Security-Policy: sandbox` on this response. Check that react-pdf and the browser viewer still work first. | no action required |
| S12 | Info | `scripts/ai/security.sh:14` | `make ai-security` cannot record results inside the agent sandbox because writes to `.ai/security-raw/` are denied, so it reports false "FINDINGS". | Agents may mistake the result for a real failure (or learn to ignore it). | Run `make ai-security` outside the sandbox, or let the script fall back to stdout when the raw folder is not writable. govulncheck and gosec are missing but not applicable (no Go). | open (tooling) |

### Evidence for S1 (local reproduction, test-generated PDFs only)
These ran in the backend venv with `PdfiumInspector`, using PDFs built by `backend/tests/pdfs.py` (no fixture files):
- Sequential, 150 inspections: all correct.
- 32 threads, 4,500 inspections (valid 300-page, user-password encrypted, truncated): valid PDFs rejected as corrupt 1,467 of 1,500 times; encrypted PDFs reported as corrupt 1,482 of 1,500 times; corrupt PDFs reported as encrypted 7 times.
- After one unlocked burst in a process, sequential inspections in the same process: 20 of 20 rejected as corrupt, including valid PDFs.
- Fresh process with a shared `threading.Lock` around `inspect()`, 32 threads, 1,200 inspections: all correct (1,500-page and 3-page counts exact).

## Manual review checklist
- [x] Injection (SQL, exec, path): every `execute` in `postgres/*.py` and `migrations.py` goes through `sql()` with `%s` parameters. There are no f-strings or concatenation with user data (the AST test enforces this, and semgrep and bandit are clean). `sql_comment()` only embeds a regex-validated 32-hex `app_tid`. The claim query uses `FOR UPDATE SKIP LOCKED` with a parameterized `make_interval`. `LocalBlobStore._resolve` rejects empty, absolute, `..`, backslash and NUL keys and checks `resolve().is_relative_to(root)` (symlink-safe). Blob keys always come from `blob_key(uuid)`. Filenames only become display names (`display_filename`: basename, printable characters only, 255 characters). There is no `eval`, `exec`, `pickle`, `yaml.load` or `shell=True`.
- [x] AuthN/AuthZ on new endpoints, ownership checks: there is no auth by design (single-user, local; plan non-goal). The compose stack publishes only `web` on `127.0.0.1`; `db`, `api` and `worker` publish no ports. The worker has no `privileged`, `cap_add` or host mounts (it shares the existing `x-app` anchor and gains only `PROCUREMENT_MIGRATIONS_DIR`). The remaining gaps without auth are cross-site upload (S3) and DNS rebinding (S4).
- [x] Secrets/PII in logs or responses: logs contain document ids, job attempts and blob keys (UUID paths) only. Filenames and file contents are never logged, and no ids appear in KPI labels. `backend/.env.example` adds only non-secret settings. Rejection messages are fixed, safe strings, and unhandled errors return FastAPI's generic 500 (`debug` is off). The exception is raw failure text in `DocumentOut.error` (S6).
- [x] Input limits and timeouts: size is checked before the magic bytes, the read is bounded to `max_bytes + 1`, `max_pages` is enforced, and encrypted and corrupt PDFs map to 400 or 413. The pool has `connect_timeout=10`, `timeout=15`, and opens with a 30 s timeout. Gaps: PDFium thread safety (S1), no isolation or timeout for PDFium (S2), no cap on reclaims (S5), multipart spooling (S7), the unpaginated list (S8).
- [x] Crypto and randomness: SHA-256 for deduplication; `secrets.token_hex` for temporary file names; `uuid4` ids. Nothing security-sensitive relies on `random`.
- [x] CORS: `allow_methods` is GET, POST, DELETE; `allow_credentials` is not set (defaults to false); origins come from settings (default `http://localhost:5173`); there is no wildcard with credentials.
- [x] Dependencies: no changes to `backend/pyproject.toml`, `backend/uv.lock`, `frontend/package.json` or `frontend/package-lock.json`. pip-audit and npm audit are clean.
- [x] Migration runner: a session-level advisory lock is released in `finally` and also on disconnect. Each file and its `schema_migrations` row are applied in one transaction. Filenames are inserted as parameters. Files come only from the configured directory and match the `NNNN_*.sql` pattern (S10 is informational).

## Accepted risks
None accepted by a human yet. S2 is described as an accepted design risk in the approved plan; the human should confirm it here or schedule the fix for phase 2.

Verdict: FAIL

## Loop 1 re-review

Inputs: the findings above, `02-implementation.md` "## Loop 1 fixes" and `03-test-report.md`
"## Loop 1 re-test" (PASS). Scope: the same uncommitted diff plus untracked files on
`feat/phase1-document-upload` (54 changed or new files, frontend untouched). Production code
was not modified, nothing was committed or pushed, and no `.env` file or `.ai/security-raw/`
file was opened or scanned. This section supersedes the verdict above.

### How the fixes were checked
- **Code review** of `pdfium/lock.py`, `pdfium/inspector.py`, `tests/pdfs.py`,
  `bootstrap/http.py`, `bootstrap/settings.py`, `bootstrap/main.py`, `bootstrap/container.py`,
  `postgres/job_queue.py`, `application/ingestion.py`, `inbound/worker.py`, `inbound/http.py`,
  `domain/models.py` and migration `0001`, plus the installed Starlette 1.10.0
  `TrustedHostMiddleware` and `parse_host_header` and the pypdfium2 5.15.2 close semantics.
- **Header probes** (throwaway `TestClient` on `create_http_app` with a dummy POST and DELETE
  route, `cors_origins=["http://localhost:5173"]`, `allowed_hosts=["procurement.lan"]`; no code
  changed). Rejected with 403: `Sec-Fetch-Site: cross-site` with an evil `Origin` or with no
  `Origin`; `same-site` from `http://localhost:3000`; `Cross-Site` and `Same-Origin` in odd
  case; an empty `Sec-Fetch-Site`; `Origin: null`; `Origin` with a trailing slash, in upper case,
  or as a prefix trick (`http://localhost:5173.evil.example`); a cross-site DELETE. Accepted: no
  browser headers (curl), `same-origin` (the nginx case), cross-site with the configured CORS
  origin. Preflight for `PUT` from an evil origin: 400. Host: `localhost`, `LOCALHOST`,
  `localhost:8080`, `127.0.0.1`, `procurement.lan` gave 200; `localhost.`, `evil.example`,
  `localhost.evil.example`, `evil.localhost`, `localhost@evil.example`, `[::1]`,
  `127.0.0.1.nip.io`, an empty Host, and `Host: evil.example` with `X-Forwarded-Host: localhost`
  gave 400.
- **Settings probe** (`Settings(_env_file=None, ...)`, run from `/tmp` so no `.env` was read):
  the default `allowed_hosts` is `["localhost", "127.0.0.1"]`; `*`, `evil*`, `a b`,
  `localhost\n`, empty and `*.` are rejected; `*.example.com` and `*.com` are accepted.
- **Tests:** `test_pdfium_inspector.py`, `test_documents_api.py`, `test_ingestion.py`,
  `test_http_and_bootstrap.py`: 97 passed. The tester's mutation results (S1, S3, S4, S5 unit
  paths killed) were read, not repeated.

### Verification per finding
- **S1 (High): fixed.** Every pypdfium2 call in the repository goes through `PDFIUM_LOCK`.
  pypdfium2 is imported in exactly two places: `PdfiumInspector`, where `inspect` holds the lock
  around `_read` (open, `FPDF_GetSecurityHandlerRevision`, `len`, and `close` in `finally`, all
  inside the lock), and the test helper `tests/pdfs.py::make_pdf`, which holds the same lock for
  `new`, `new_page`, `save` and `close` (closing a pypdfium2 document also closes its child
  pages, so no page finalizer runs later outside the lock). `make_encrypted_pdf` builds bytes by
  hand and does not touch PDFium. There are no other code paths: the worker does not use PDFium
  in phase 1, and nothing else imports it. `PdfiumInspector.inspect` is the only public entry.
  Residuals (Info, no action now): if `document.save` raised inside `make_pdf`, the document
  would be closed later by its finalizer, outside the lock (test-only, never seen). In phase 2,
  Docling's pypdfium2 backend in the worker process must also serialize on `PDFIUM_LOCK` (or
  run one document per process); the lock is per process, so the API and the worker do not
  interfere with each other.
- **S3 (Medium): fixed.** `reject_cross_site` runs for every method other than GET, HEAD and
  OPTIONS, before routing and before the body is read. A cross-site page always gets
  `Sec-Fetch-Site: cross-site` (or `same-site` from another local port) from a modern browser
  and cannot forge it or `Origin` (both are forbidden request headers). It is then rejected
  unless its `Origin` is listed in `cors_origins`. Only the exact strings `same-origin` and
  `none` pass without an `Origin` check; any other or odd value falls through to the stricter
  path. A method in lower case is treated as unsafe. With `Sec-Fetch-Site` missing (older
  Safari), browsers still send `Origin` on cross-origin POSTs (or `null` under `no-referrer`,
  which is rejected). A request with neither header passes, which is acceptable: browsers always
  send at least one of them on a cross-site POST, so only non-browser clients get through, and
  those are not a CSRF vector. Getting `same-origin` would need a page on the app's own origin.
  DNS rebinding is now blocked by S4, and uploaded PDFs are served as `application/pdf` with
  `nosniff`. The `cors_origins` exemption is an exact string match (no prefix, wildcard or case
  folding), so a literal `*` in `cors_origins` is not honored by this check. Residual (Info):
  the trusted origin defaults to `http://localhost:5173`, so any local dev server on that port
  can POST and DELETE, just as it can already read through CORS. Never add `null` to
  `cors_origins`.
- **S4 (Medium): fixed.** `TrustedHostMiddleware` is the outermost middleware and allows
  `LOCAL_HOSTS` plus `allowed_hosts`. The setting's pattern rejects a bare `*` and any `*` that
  is not a leading `*.`, and the default has no wildcard. Starlette compares the Host header
  (lower-cased, port stripped) exactly or by `*.` suffix, rejects a malformed or missing Host
  with 400, and ignores `X-Forwarded-Host`. nginx forwards the client's Host (`$host`), so a
  rebinding domain reaches the API with its own name and gets 400. Residuals (Low, operator
  configuration): a broad entry such as `*.com` passes validation and would re-open rebinding
  for that suffix; the docs should say to list exact names. The optional nginx `server_name`
  and `default_server` follow-up is still open. `[::1]` is rejected, which affects availability
  only.
- **S5 (Low, raised to Medium/High by the tester's gap): fixed by review; the SQL is untested
  until the integration suite runs.** The claim query hands out a stale `running` job only while
  `attempts < max_attempts`, and `fail_abandoned` takes only stale `running` jobs with
  `attempts >= max_attempts`. The two predicates are disjoint, so a job can never be both
  reclaimed and given up. Both use `FOR UPDATE SKIP LOCKED` in autocommit (READ COMMITTED)
  statements. When a row was changed by a committed concurrent statement, Postgres re-checks
  the WHERE clause against the new version, which is then `running` with a fresh `locked_at`,
  or `failed`. So two workers cannot claim or give up the same job, and at worst a duplicate
  `_give_up` finds the document already `failed` and returns. `attempts` is only ever
  incremented (`attempts = attempts + 1`; `CHECK (attempts >= 0)`). No statement resets it:
  `fail(retry=True)` keeps it and is used only while `attempts < max_attempts`, and a duplicate
  upload does not enqueue. A fresh job (attempts 0) only appears after the user deletes and
  re-uploads, which is a deliberate user action, and cross-site uploads are now blocked by S3. A
  malformed `app_tid` (the old secondary cause) can no longer loop forever either: the job stays
  `running`, is reclaimed at most `max_attempts` times, then is given up. Residuals (accepted
  in loop 1): the `fail_abandoned` update and the document update are two statements, and there
  is no fencing on `complete` and `fail` (S9).
- **S6 (Low): fixed.** `documents.error`, which `DocumentOut.error` returns to clients, is only
  ever written from fixed constants: `user_message()` (3 messages), `WORKER_STOPPED`, and "the
  worker stopped before finishing" in `_restart`. The exception text, truncated to 500
  characters, goes only to `jobs.last_error` (never exposed by the API) and to
  `logger.exception`. Upload rejection messages are fixed strings; the size message includes
  only the configured limit.

### Findings after loop 1
| ID | Severity | Status | Note |
|----|----------|--------|------|
| S1 | High | **fixed** | One process-wide lock covers every pypdfium2 call (inspector and test helper); no bypass found. Phase 2 Docling must use it too. |
| S2 | Medium | open, **accepted deferral** (phase 2) | PDFium still parses untrusted bytes in the API with no time or memory limit; S1 limits it to one file at a time. The human still has to confirm this in "Accepted risks". |
| S3 | Medium | **fixed** | No bypass with missing, odd-case or empty headers, `Origin: null` or prefix tricks. The exemption is an exact match on `cors_origins`. |
| S4 | Medium | **fixed** | No wildcard by default; bare `*` rejected; Host compared exactly; `X-Forwarded-Host` ignored. Low residual: broad `*.tld` entries are allowed by validation. |
| S5 | Low (tester: Medium/High) | **fixed** (review; integration tests not run) | Reclaim and give-up predicates are disjoint; `SKIP LOCKED` with re-check; `attempts` is never reset. |
| S6 | Low | **fixed** | Only fixed messages reach clients; the raw detail goes to the log and `jobs.last_error`. |
| S7 | Low | open, accepted deferral | Multipart spooling; nginx 100 MB cap. Cross-site bodies are now rejected before they are read. |
| S8 | Low | open, accepted deferral | Unpaginated list (before phase 5). |
| S9 | Low | open, accepted deferral | No fencing on `complete` and `fail` (before multiple workers). |
| S10 | Info | open, accepted deferral | Advisory lock without a timeout. |
| S11 | Info | no action required | Optional `Content-Security-Policy: sandbox` on the file response. |
| S12 | Info | open (tooling) | `make ai-security` still cannot write in the sandbox; semgrep also needs `SEMGREP_LOG_FILE` set to a writable path. |
| S13 | Info | false positive | semgrep `formatted-sql-query` / `sqlalchemy-execute-raw-query` at `backend/tests/integration/conftest.py:58` (`DROP SCHEMA ... {name}`). `name` is `it_` plus 12 hex characters of `uuid4`, generated in the fixture (test-only, no outside input). Optional: `psycopg.sql.Identifier`. |
| S14 | Info (pre-existing, outside this change) | open | `npm audit` including dev dependencies: tinypool GHSA-5gmw-xhrv-c9v3 and GHSA-85c8-ppgw-ccpr (advisory severity critical), plus @vitest/mocker GHSA-82fw-gwwq-j7x9 and GHSA-qxg6-89mg-rqv8 (moderate), through `vitest ^3`. These are test tools only, not in the production bundle (`--omit=dev`: 0), the frontend dependency files are unchanged by this branch, and exploiting them needs attacker-controlled worker options or access to the test runner. Upgrade vitest in a separate change. |

### Scanners (loop 1)
Output went to the terminal only. File-scoped scanners got the 54 changed and untracked files;
the only env file in that list is `backend/.env.example`.

| Tool | Result |
|------|--------|
| gitleaks 8.30.1 | `dir --redact` on each of the 54 changed and untracked files: no leaks. `git --redact` on history (2 commits): no leaks. |
| bandit 1.9.4 (`-r backend/src -ll`) | 0 medium/high. All severities: the same 6 Low `B101 assert` in untouched files as before. |
| pip-audit 2.10.1 | `uv export --frozen --no-dev --all-extras` (580 lines): "No known vulnerabilities found". `pyproject.toml` and `uv.lock` unchanged. |
| semgrep 1.187.0 (`p/default`, `--no-git-ignore`, the changed files except `.md`, untracked included) | 1 location, 2 rules: S13 (false positive, test fixture). Nothing in `backend/src`, `db`, compose or the Makefile. |
| npm audit (`frontend`) | `--audit-level=high --omit=dev`: 0 vulnerabilities. Including dev dependencies: 3 (2 critical, 1 moderate), pre-existing and dev-only (S14). |
| govulncheck, gosec | Not applicable (no `go.mod`). |

### Accepted risks (loop 1)
The orchestrator accepted S2, S7, S8, S9 and S10 as deferrals in loop 1; none is High or
Critical. S2 is a Medium design risk from the approved plan, and the human should still confirm
it here or schedule it for phase 2. Before merge, a human should run `make dev-db` and
`make test-integration`, which cover S5's SQL and AC6. S14 is pre-existing and outside this
change, but it is worth a separate vitest upgrade.

Verdict: PASS
