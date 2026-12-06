# Security review: 20261204-phase2-docling-parser

Branch `feat/phase2-docling-parser`. Reviewed: the uncommitted diff against `main` plus untracked files
(57 paths: `backend/src`, `backend/tests`, `db/migrations/0002_parsing.sql`, `backend/Dockerfile`,
`backend/pyproject.toml`, `backend/uv.lock`, `backend/.env.example`, `Makefile`, `docs/`, this run folder).
`docker-compose.yml` has not changed, but I reviewed it for the worker. Inputs: `01-plan.md`,
`02-implementation.md`, `03-test-report.md` (Loop 2 PASS), and the Phase 1 report
`.ai/runs/20261202-phase1-document-upload/04-security-report.md`.

I changed no code, committed nothing and pushed nothing. I did not open or scan any `.env` file, fixture PDF or
`.ai/security-raw/` file. To check what Docling does at runtime, I downloaded the locked `docling_slim-2.155.0`
wheel from the URL in `uv.lock` to `/tmp` and read its source. It was not installed.

## Scanners
`make ai-security` still cannot write to `.ai/security-raw/` inside the agent sandbox (Phase 1 S12), so I ran
each scanner directly with output to the terminal. File-based scanners got only the changed and untracked paths.
The only env file among them is `backend/.env.example`.

| Tool | Ran | Result |
|------|-----|--------|
| gitleaks 8.30.1 | yes | `dir --redact` on each of the 57 changed or untracked files, plus the new `docling/` and `tests/docling/` folders: no leaks. `git --redact` on history: no leaks. |
| bandit (backend venv, `-r backend/src`) | yes | `-ll`: 0 medium or high issues. All severities: B404 and B603 at `docling/isolated.py:19,121`, which are false positives (I6). Six B101 `assert` warnings are in files this change does not touch. |
| pip-audit (backend venv) | yes | Ran on `uv export --frozen --no-dev --all-extras` (2,967 lines, including docling 2.155.0, torch 2.15.0, rapidocr 3.10.0, docling-parse 7.28.0, docling-ibm-models 4.0.5): "No known vulnerabilities found". |
| semgrep (`p/default`, `--no-git-ignore`) | yes | 44 changed code and config files (all except `.md`, `uv.lock` and `.env.example`), untracked files included: 0 results, 0 errors. Semgrep needs network access to fetch `p/default`. Inside the sandbox it failed with a proxy 403 and printed nothing in `--quiet` mode, so it looked clean. I re-ran it with network access. |
| npm audit | no | Not re-run. No `frontend/` file has changed on this branch (Phase 1: 0 production vulnerabilities). |
| govulncheck, gosec | no | Not applicable (no `go.mod`). |

## Findings
| ID | Severity | Location | Issue | Exploit scenario | Fix | Status |
|----|----------|----------|-------|------------------|-----|--------|
| M1 | **Medium** | `library/application/ingestion.py:143-145,190-197` (runs in the worker **parent**); `library/domain/parsing.py:90,135-140` (`_PART_FAMILY`); `parsing.py:222,235` (`merge_continued_tables`); `adapters/outbound/docling/codec.py:18,71-75` (no limit on element count or text size) | The parse time limit covers only the child process. After the child returns, the worker parent runs `extract_metadata`, `drop_page_furniture`, `merge_continued_tables` and `attach_footnotes` on child output that comes from an untrusted PDF. This step has no time limit and no size caps (up to 256 MB of JSON). Two paths are quadratic. (1) `_PART_FAMILY = \b([A-Z]{1,6}\d{3,}[A-Z0-9-]*)\b`: `\d{3,}` and `[A-Z0-9-]*` overlap, so a long token that fails the closing `\b` backtracks in O(n²). (2) `merge_continued_tables` scans `reversed(merged)` back to the last table for every element, and also calls `merged.index(...)`, which is O(n²) in the number of elements. | A crafted datasheet whose first-page heading holds one long token (for example `A111…1a`) or a huge number of text elements hangs the single worker for hours, so nothing else in the queue is ingested. Measured on this branch: `extract_metadata` with a 25 k / 50 k character heading took 1.7 s / 6.8 s (about 45 min at 1 M characters, and the 256 MB cap allows far more). `merge_continued_tables` with 10 k / 20 k / 40 k elements after one table took 0.6 s / 2.3 s / 9.5 s (about 1.6 h at 1 M elements). This bypasses `parse_timeout_s` (AC9), the control that this phase adds for hostile PDFs. The S5 reclaim cap does not help, because the worker hangs; it does not crash. The extracted `part_family` length is also unbounded, and it is stored and returned in every document listing. | (a) Bound the regex, for example `\b([A-Z]{1,6}\d{3,12}[A-Z0-9-]{0,24})\b`, and match only the first ~200 characters of each heading. Checked: 1 M characters take 6 ms and still give `ESD5581`, `PDS3200-13`, `SIT7101AI-23`. Check the other metadata regexes the same way. (b) Make `merge_continued_tables` O(n): keep the index of the last table instead of scanning back and calling `index()`. (c) In `decode_result`, enforce caps: a maximum element count (for example `page_count × 1000`) and a maximum text, label or cell length (for example 64 KiB). Reject with `InvalidParseResultError`, or truncate. (d) Add regression tests: a 1 M-character heading and 200 k elements must finish `_clean` plus `extract_metadata` in under 1 s. | **open, must fix before PR** |
| L1 | Low | `adapters/outbound/docling/isolated.py:42-65,121-126`; `docker-compose.yml:16-24` (the worker inherits `backend/.env`, `PROCUREMENT_DATABASE_URL`, the r/w `blobs` volume and `host.docker.internal`) | The scrubbed child environment is defense in depth only. The child runs under the same uid as the worker, and the worker process is dumpable, so the child can read `/proc/<ppid>/environ`. That gives it every model key from `backend/.env` and the database URL with its password. The child also has the worker's network egress, can reach the host gateway, and has write access to every stored datasheet. | Requires code execution in the child through a crafted PDF (a memory bug in PDFium, docling-parse or Tesseract). The attacker can then read the parent's environment, connect to Postgres, call model APIs with the user's keys, and read or tamper with every datasheet (NDA data). The plan's "no API keys in the child env" (AC12) holds for the env block but does not contain such a child. | On Linux, call `prctl(PR_SET_DUMPABLE, 0)` in the worker before it starts children (`/proc/<pid>/environ` then becomes root-owned). Mount `blobs` **read-only** for the worker: it only reads blobs, and deletes happen in the API. Harden the worker service: `cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`, `pids_limit`. Later, consider running the child under a separate uid or in a network-less namespace. | open (hardening) |
| L2 | Low | `bootstrap/parse_child.py:41-42` (only `RLIMIT_CORE`); `isolated.py:96,120-126,156-157`; Docling 2.155 `models/stages/ocr/tesseract_ocr_cli_model.py:350` (`NamedTemporaryFile(delete=False)`) | The child has no size or OOM limits, and its temp files are not cleaned after a kill. There is no `RLIMIT_FSIZE`, so the child can fill the disk before the 256 MB result check runs (`codec.py:54`). The child inherits `TMPDIR`, not the per-parse work directory. Docling's Tesseract engine writes page-region PNGs (rendered datasheet content) there, which leak on SIGKILL (timeout or OOM) and stay in the container's writable layer. `_kill` returns early when the group leader has already exited, so grandchildren (`tesseract`) of a crashed child are not killed. There is no `oom_score_adj`, so a cgroup OOM is expected, but not guaranteed, to pick the child rather than the worker. | Repeated timeouts or crashes on hostile or huge PDFs fill `/tmp` or the disk, and leave fragments of NDA datasheet images on disk. | Set the child's `TMPDIR` to the parent's `TemporaryDirectory` (its cleanup then removes everything). In `parse_child`, set `RLIMIT_FSIZE` (for example 512 MB) and write `1000` to `/proc/self/oom_score_adj`. In `_kill`, always call `os.killpg` (ignoring `ProcessLookupError`); the pgid cannot be reused while group members exist. | open |
| L3 | Low | `library/application/ingestion.py:157-158` (`_save` is an upsert, `postgres/documents.py` `save`) | The final `start_indexing` and `mark_ready` writes use `save()` (`INSERT … ON CONFLICT DO UPDATE`), not `update()`. A delete that lands after `elements.replace` re-creates the `documents` row (filename, sha256, metadata) with no file and no elements. The tester raised this in a note. | The user deletes an NDA datasheet while it is finishing. A ghost row reappears in the list, and re-uploading the same file is reported as a duplicate of the ghost. The deletion is not honoured. The window is narrow. | Use `update()` for these two writes, and turn `False` into `DocumentGoneError` (the job completes, as for a delete during parsing). | open |
| L4 | Low | `library/adapters/inbound/http.py:166-176`; `postgres/elements.py:69-92` | `GET /api/documents/{id}/elements` has no pagination (plan Q9), and nothing limits how much text one document may have (see M1(c)). | A very large or crafted document produces a response of hundreds of MB, which uses a lot of API memory. Requests come only from the local user (cross-site and Host guards hold). | Covered by the caps in M1(c). Optionally add `limit` and `offset` together with Phase 1 S8. | open (accepted per Q9 once M1(c) caps exist) |
| L5 | Low | `backend/Dockerfile:43-44`; Docling 2.155 `datamodel/layout_model_specs.py:79-109` (`revision="main"`), `rapid_ocr_model.py:772` (URL download without a hash check) | Model artifacts baked into the worker image are neither pinned nor verified. Each `docker compose build worker` fetches the current `main` of the layout repositories and RapidOCR files without checksums (TableFormer is pinned to `v2.3.0`). The child loads these models with torch. `ghcr.io/astral-sh/uv:0.9` is a tag, not a digest (pre-existing). | A compromised or silently changed upstream model ends up in the next image build, and builds are not reproducible. | Commit a `sha256sum` manifest of `/opt/docling-models` and verify it in the `RUN` step, or pin the HF revisions. Pin the uv image by digest. Keep the models root-owned and read-only (they are today). | open (supply chain) |
| I1 | Info | `http.py:168`; `postgres/elements.py:80` | `page` has `ge=1` but no upper bound. A value above 2³¹−1 makes `%s::int` raise "integer out of range", which returns a generic 500 (no detail leaked). Found by review; it needs Postgres to reproduce. | None beyond a 500. | `Query(ge=1, le=100_000)`, or the `max_pages` setting. | open |
| I2 | Info | `Dockerfile:44`; `isolated.py:51-53`; Docling `datamodel/settings.py:74-83`, `rapid_ocr_model.py:576-604`, `pipeline_options.py:1543` | Network during parsing. In the worker image, parsing makes **no outbound calls** by default. `DOCLING_ARTIFACTS_PATH` is read by Docling's settings (`env_prefix="DOCLING_"`) and passed to the child. With an artifacts path, RapidOCR is "fully-offline" and raises when files are missing instead of downloading. `HF_HUB_OFFLINE=1` is passed through, and `enable_remote_services` defaults to False (`PdfPipelineOptions` does not set it). Host runs (`make test-parser`, a host worker) without these variables download from Hugging Face and RapidOCR's model host on first use. The worker container itself has egress, which later phases need for Azure. | None in the container. | Document that host runs fetch models; optionally set `HF_HUB_OFFLINE=1` in `make test-parser` once the models are cached. | no action required |
| I3 | Info | `parse_child.py:47`; `isolated.py:121-126` | Logs. Application log lines in the parent and the child carry only ids, counts, the OCR engine and exit codes. `jobs.last_error` gets only "the parser process ended with exit status N" or codec messages, which carry no element text. `documents.error` gets only the fixed messages. The child's stdout and stderr go to the worker log, so third-party loggers (Docling, RapidOCR, Tesseract stderr in Docling's OSD error) and a `logger.exception` traceback could contain short PDF-derived fragments. KPI labels are bounded: `kind` (9 values), `source` (3), `ocr` (true/false), `stage`, `outcome`, and `error_type` (exception class names). There are no ids, filenames or text in labels. | Low-value fragments in local container logs. | Optionally set third-party loggers to WARNING in the child. | no action required |
| I4 | Info | `bootstrap/settings.py:102,136-138` | `job_stale_after_s` may be set below `parse_timeout_s`. Nothing validates it, and the job would be reclaimed while still parsing once more than one worker runs (Phase 1 S9). | None with one worker. | Validate `job_stale_after_s > parse_timeout_s + kill margin`. | open (with S9) |
| I5 | Info | `scripts/ai/security.sh` | Phase 1 S12 still applies: `make ai-security` cannot write in the sandbox. Semgrep also needs network access for `p/default`; without it, `--quiet` makes a failed rule fetch look clean. | Agents may report a false PASS. | Let the script fall back to stdout, and treat a semgrep exit code other than 0 or 1 as an error. | open (tooling) |
| I6 | Info | `isolated.py:19,121` | Bandit B404 and B603 (subprocess). | — | False positive: argv list built from `sys.executable` and fixed flags, no shell, `stdin=DEVNULL`, allow-listed env, own session; inputs are a UUID blob path, a JSON options string from settings, and a regex-validated app_tid. | false positive |

## Manual review checklist
- [x] **Parse child: argv and input.** `Popen` gets an argv list with no shell (`isolated.py:121-126`). `--pdf` is `blobs.path(blob_key(uuid))`: absolute and UUID-based, so it cannot be read as a flag. `--options` is `DoclingOptions.to_json()` from settings, which the child re-validates in `from_json`: engine `rapidocr` or `tesseract`, known mode, `batch_pages >= 1`. `--app-tid` is regex-validated by `bind_app_tid` in the child. If it is invalid, the child exits 1.
- [x] **Parse child: environment.** Only the allow-list is passed (`PATH`, `HOME`, locale, `TMPDIR`, `PYTHONPATH`, `VIRTUAL_ENV`, `DOCLING_ARTIFACTS_PATH`, `HF_HUB_OFFLINE`, `HF_HOME`, thread vars) plus `PROCUREMENT_LOG_LEVEL`. There are no `PROCUREMENT_*` keys, no database URL and no proxy variables. A unit test asserts that no `*_KEY`, `DATABASE` or `SECRET` variable is present, and the tester killed the "unscrubbed env" mutation. Residual risk: L1.
- [x] **Parse child: timeout and kill.** Monotonic deadline; on timeout, a crash, or an exception from the progress callback (document deleted), `finally` calls `os.killpg(SIGKILL)` on the child's own session. Tests cover the timeout, killed grandchildren, a SIGKILLed child (OOM-like) after which the worker carries on, and timeout and crash as final failures (no retry loop). Gaps: L2 and **M1**, where parent-side work has no time limit.
- [x] **Crashing or hostile PDF output.** The result is read as JSON (never pickle). The file size is checked before reading (256 MB), `NaN` and `Infinity` are rejected, and every element is rebuilt through the domain constructors (`BBox` in `[0,1]`, integer pages, string-only grids, enum kinds and sources). `keep_valid` drops pages outside `1..page_count`. Progress is capped at 1 KiB and clamped. NUL is stripped before storage. Gaps: no element-count or text-length caps, and super-linear post-processing (**M1**).
- [x] **Temp files.** The per-parse `TemporaryDirectory` (mode 0700) is removed after the child has been killed. The result and progress files are written atomically. Gap: Docling's own temp files in the inherited `TMPDIR` (L2).
- [x] **OCR engine config.** `docling_options` accepts only `rapidocr`, `tesseract` and `off`. `vision_llm` and `azure_document_intelligence` raise `UnsupportedOcrEngineError` in `build_library`, so the worker refuses to start (and so does the API, which is harmless). The child refuses any engine except `rapidocr` or `tesseract`. `azure_document_intelligence` additionally needs `ALLOW_EXTERNAL_MODELS`. The default is `rapidocr` with the torch backend; no `onnxruntime` is added. No outbound network during parsing in the image (I2).
- [x] **SQL and migration.** Every new statement goes through `sql()` (with the app_tid comment) using `%s` parameters: elements `DELETE` plus `executemany` `INSERT` in one transaction, the filtered `SELECT` with `%s::int = ANY(pages)` and `kind = ANY(%s::text[])`, documents `UPDATE`, and `_SELECT + " WHERE …"` (a `LiteralString` constant). There is no f-string or concatenation with data, and the AST test plus the integration recording cursor enforce this. `0002` is additive: `IF NOT EXISTS`, `CHECK` on `kind`, `source` and `ordinal`, FK `ON DELETE CASCADE` (deleting a document removes its elements), an index on `(document_id, ordinal)`, and `0001` is untouched. Element text size: unbounded `text` and `jsonb` (M1(c), L4).
- [x] **AuthN/AuthZ.** No auth by design (single user, only `web` published on 127.0.0.1). The new endpoint is read-only GET, so it is not subject to the cross-site guard; DNS rebinding is blocked by `TrustedHostMiddleware`. `kind` is limited to 200 characters and validated against the enum (422), `page >= 1`, and the document id is a UUID (422).
- [x] **Secrets and PII in logs and responses.** See I3. `DocumentOut` gains metadata (regex-extracted, but `part_family` is unbounded until M1(a)) and progress. Errors returned to clients are fixed messages.
- [x] **Worker container.** `USER app` (uid 10001); no secrets in the image (the env comes from `env_file` at runtime); models in `/opt/docling-models` are downloaded as root, so they are read-only for `app`; `HF_HUB_OFFLINE=1`; the API target has no Docling (`uv sync --no-dev` without `--extra worker`). It needs network only for Postgres (and model providers in later phases). Hardening: L1 and L5.
- [x] **Dependencies.** The only addition is `docling-core==2.108.0` in the **dev** group (exact pin, same as the worker lock; the `uv.lock` diff is 2 lines). `worker = ["docling>=2.60"]` is pre-existing and resolved by the lock to docling 2.155.0, torch 2.15.0 and rapidocr 3.10.0. pip-audit is clean. Risk notes: torch loads model files (L5), and the floor `>=2.60` in `pyproject.toml` lets a `uv lock --upgrade` move far; consider `docling>=2.155,<3`.
- [x] **Crypto and randomness.** No changes (`uuid4` element ids).

## Phase 1 controls (regression check)
| Phase 1 item | Status on this branch |
|--------------|-----------------------|
| S1 (High) PDFium thread safety | **Not regressed.** pypdfium2 is imported in `pdfium/inspector.py` (all calls under `PDFIUM_LOCK`) and `docling/converter.py` (`count_pages` holds Docling's `pypdfium2_lock` around open, `len` and `close`; it runs only in the child, which is single-threaded at that point). The test helpers `tests/pdfs.py` and `test_parser_pdfs.py` hold `PDFIUM_LOCK`. The worker parent does no PDFium work. The AST lock test passes (5/5), including the self-test. |
| S3 cross-site guard, S4 TrustedHost, S11 nosniff, display filename, blob path traversal | **Unchanged.** `git diff main` is empty for `bootstrap/http.py`, `local/blob_store.py`, `domain/upload.py`, `pdfium/*`, `postgres/sql.py`, `postgres/job_queue.py` and `frontend/nginx.conf`. The file response still sends `X-Content-Type-Options: nosniff` (`http.py:191`). These tests pass: `test_http_and_bootstrap`, `test_documents_api`, `test_local_blob_store`, `test_upload*`, `test_pdfium_inspector`, `test_isolated_parser`, `test_ingestion_isolated`, `test_pdfium_lock_usage`, `test_wiring` and `tests/architecture` (247 passed). |
| S2 PDFium in the API without isolation | Still open (accepted deferral). Phase 2 isolates Docling but leaves `PdfiumInspector` in the API, as the plan says. |
| S5 reclaim cap | Unchanged. It covers worker crashes but not a hung worker parent (M1). |
| S6 user-safe errors | Holds: the new `PARSE_TIMEOUT` and `PARSE_FAILED` messages are fixed strings; detail goes to logs and `jobs.last_error`. |

## Accepted risks
None accepted by a human in this run. The plan accepts the unpaginated elements endpoint (Q9); L4 is acceptable once the M1(c) caps exist. L1, L2, L3, L5 and the Info items can be deferred if the human agrees.

## To pass this gate
Fix M1 (a) and (b), and preferably (c), with the regression tests in M1(d). Then re-run this review.

Verdict: FAIL

## Re-review (loop 2)

Scope: the "Loop 2 fixes (M1)" section of `02-implementation.md` and the code it changed. Going by file
modification times, loop 2 touched only `library/domain/parsing.py`, `adapters/outbound/docling/codec.py`
and three test files (`test_parsing_rules.py`, `test_docling_support.py`, `test_ingestion_parsing.py`).
`isolated.py`, `ingestion.py`, `parse_child.py`, `http.py` and `docker-compose.yml` were not changed after
the first review. I changed no code, committed nothing and pushed nothing. I did not open any `.env` file,
fixture PDF or `.ai/security-raw/` file. All timings come from my own scripts, run with
`backend/.venv/bin/python` (Python 3.13) on this laptop, with inputs built in memory or in a temp directory.

### Scanners (loop 2 files)
| Tool | Result |
|------|--------|
| bandit `-ll -r backend/src` | 0 medium or high issues. Run as `python -m bandit`: the console scripts in `backend/.venv/bin` have a stale shebang that points to the old `procurement-app/backend/.venv`, a local tooling problem. |
| gitleaks `dir --redact` | No leaks in `parsing.py`, `codec.py`, the three test files or `02-implementation.md`. |
| semgrep `p/default` (with network) | 290 rules on the 5 changed code files: 0 findings, exit 0. It needed `SEMGREP_LOG_FILE` and `SEMGREP_SETTINGS_FILE` redirected into the workspace, because in the sandbox it cannot write `~/.semgrep`. Before that, it crashed with exit 1 and scanned nothing (I5 still applies). |
| pip-audit, npm audit | Not re-run: loop 2 changed no dependencies (`uv.lock` and `pyproject.toml` are unchanged since the first review). |
| pytest `tests/unit tests/architecture` | 489 passed, including the new hostile-input regression test, the codec cap tests, the isolation and kill tests, the PDFium lock AST test and the architecture tests. |

### 1. M1 is closed
- **Part-family regex.** `_PART_FAMILY` is now `\b([A-Z]{1,6}\d{3,12}[A-Z0-9-]{0,24})\b` (`parsing.py:93`).
  Every repeat is bounded, so each match attempt does at most about 42 steps, and `part_family` can be at
  most 42 characters.
- **Document-number regex.** `_DOC_NUMBER_LABELLED` now uses `\s*(?::\s*)?` (`parsing.py:81-84`), so there
  are no longer two adjacent whitespace runs. I also re-checked the other metadata and footnote regexes
  (revision, dates, slash and DS numbers, `_NOTE_MARKER`, `_NOTE_LABEL`, `_ROW_NOTE_REF`, `_TRAILING_NOTE`,
  `_furniture_key`) on 1 M-character inputs. All are linear.
- **`merge_continued_tables` is linear.** It is one pass that keeps the parts of the last table and joins
  each chain once (`parsing.py:218-257`). There is no backward scan and no `index()` call.
- **The caps are enforced before the heavy post-processing.** `decode_result` rejects a list of more than
  `MAX_ELEMENTS = 200_000` elements before decoding any element (`codec.py:74-77`). It then checks every
  string against `MAX_ELEMENT_TEXT_CHARS = 100_000` before it returns (`codec.py:78-80, 92-103`).
  `IsolatedParser.parse` is the only path that runs in production (`container.py:90`), and it calls
  `decode_result` before ingestion runs `extract_metadata` or `_clean` (`isolated.py:115`,
  `ingestion.py:142-145`). Element decoding before the string check is linear, and the 256 MB file cap
  still applies first.

Timings (my runs, seconds):

| Input | Time |
|-------|------|
| `extract_metadata`, 1 M-character first-page heading: `A1` repeated / `A` + digits + `a` / 1 M capital letters / `AAAAAA` + 12 digits + `-`… + `a` / `A111-` repeated / `A1 ` repeated | 0.031 / 0.042 / 0.037 / 0.052 / 0.065 / 0.066 |
| `extract_metadata`, 1 M-character text: `Document No` + spaces + `x` / `Document No:` + spaces / `Rev` + spaces + `x` / `Rev 1 -` + spaces / `Jan` + spaces + `x` / `DS1` repeated / `AB123` repeated | 0.064 / 0.052 / 0.047 / 0.049 / 0.051 / 0.030 / 0.029 |
| `parse_notes` and `_referenced_notes` on 1 M-character adversarial strings (6 shapes) | 0.017 to 0.064 each |
| 200 k elements (a 1 M-character heading, a table continued over about 100 k pages, 100 k `Document No` texts): `extract_metadata(strip_nul(...))` plus `ProcessNextJob._clean` | **0.426** |
| 200 k text elements after one table: `merge_continued_tables` / full `_clean` | 0.021 / 0.204 |
| `decode_result`, 200 000 elements at the limit (32.8 MB) | 2.02 (JSON decode plus domain constructors, linear) |
| `decode_result`, 200 001 elements | 0.33, rejected |

Before the fix, the same shapes took 6.8 s at 50 k characters and 9.5 s at 40 k elements, both quadratic.
A worker hang that bypassed the parse timeout is no longer possible through these paths.

### 2. Cap coverage and bypass attempts
**Covered.** I put 1 M characters in each field of a decoded result. Each case was rejected in about 1 ms
with `InvalidParseResultError`, and the message gives sizes only: `text`, `label`, a non-first
`section_path` entry, a header cell, a row cell and a `row_notes` cell. Non-text fields cannot carry text:
`kind` and `source` must be enum values, provenance holds integer pages and four numbers in `[0,1]`, and
`page_count` and `pages_without_text_layer` must be integers. Python's int-to-string digit limit rejects
huge integer literals while the JSON is parsed.

**Not covered, by design:** counts inside one element (rows, cells per row, header rows, `section_path`
entries, provenance entries). These are bounded only by the 256 MB file cap. The cleanup steps are linear
in all of them, so this is not a time problem in itself. The gap is that the parent renders markdown, and
the rendering can **amplify** small input after the caps have passed (L6 below).

### 3. New findings
| ID | Severity | Location | Issue | Exploit scenario | Fix | Status |
|----|----------|----------|-------|------------------|-----|--------|
| L6 | Low | `library/domain/models.py:185-207` (`TableData.to_markdown`), called by `parsing.py:256` (`_join_parts`) and `parsing.py:336-337` (`attach_footnotes`) in the worker parent | The markdown the parent renders can be far larger than the capped input, because every string is under 100 k characters but the output is not limited. (A) `attach_footnotes` copies the full text of every cited footnote into the `Notes` cell of every row that cites it. The `row_notes` jsonb stores the same text again for each row. Measured: a 0.16 MB result (4 000 rows whose first cell ends in a letter and a digit, plus one 100 k-character footnote `1. …`) becomes 400 M characters of element text in 0.30 s, 2 494 times the input. With 99 cited notes per row, a 9.9 MB result becomes 208 M characters with only 20 rows. (B) `to_markdown` pads every row to the widest row, which is quadratic. 4 000 empty rows plus one 4 000-cell row, merged with a continuation table, turn a 0.03 MB result into 48 M characters (1 481 times the input). Peak RSS of my test process was 1.2 GB. Time grows linearly with the output, so the worker does not hang; it runs out of memory or the database rejects the row. | (A) can be reached from PDF content alone. One example is a table continued over a few hundred pages with tens of thousands of rows like `VCC1`, and one footnote of tiny-font text up to 100 k characters on one of its pages. That builds several GB of strings. The worker container then hits its 12 GB `mem_limit` and is OOM-killed, or Postgres rejects the value (1 GB `text` limit, about 255 MB `jsonb` limit) and the job fails. With `restart: unless-stopped`, `job_max_attempts = 2` and the S5 reclaim cap, the job ends as failed after at most two crashes, and other jobs then continue. If the Docker VM has less than 12 GB, the VM's OOM killer may pick another container, such as Postgres. (B) needs malformed grids that Docling does not produce (its grids are rectangular), so it requires a compromised child, which L1 already covers. | Bound the rendered size, not only the input strings. In `codec.py`, reject a table whose `rows × widest row` exceeds a cell cap (for example 200 k cells), and reject or pad ragged rows there. In `attach_footnotes`, limit the note text attached per table (for example at most 64 KiB of distinct note text per table), or render each note once below the table and keep only the note numbers in the row cells. Optionally, check the total text length after `_clean` before `elements.replace`. Add a regression test with 4 000 citing rows and a 100 k-character footnote. | open (follow-up with L4) |
| I7 | Info | `codec.py:86-89`; `element_json.py:90-94`; `ingestion.py:219-226` | The enum error path puts the child's whole `kind` or `source` value into the exception message, which can be up to about 256 MB, since these values are not length-capped. `jobs.last_error` is truncated to 500 characters, but `logger.exception` writes the full message to the worker log. The implementer listed this as a follow-up. | Only a compromised child can do this; the result is one very large log line. | Truncate the value in the message (for example `repr(value)[:80]`), or leave the value out. | open |

Nothing else new. The loop 2 error messages give only counts and sizes. `strip_nul` still removes NUL from
every string field it cleaned before (`_has_nul` checks the same fields). There is no new I/O, subprocess
call, SQL statement, endpoint or dependency. The `IndexError` in `merge_continued_tables` on a table with
empty provenance is pre-existing; it fails the job and does not hang it.

### 4. Earlier controls (regression check)
- **Phase 1:** `git diff main` is empty for `bootstrap/http.py`, `local/blob_store.py`, `domain/upload.py`,
  `pdfium/*`, `postgres/sql.py`, `postgres/job_queue.py`, `frontend/nginx.conf` and `docker-compose.yml`. S1
  (the PDFium lock AST test), S3, S4, S11 and S6 are as described in the table above. S2 is still the
  accepted deferral. The related tests pass.
- **Phase 2 items from the first review:** the scrubbed child environment, the argv list with no shell, the
  timeout followed by `killpg`, JSON-only results with a strict decoder, the 256 MB and 1 KiB size caps,
  re-validation through the domain constructors, the OCR engine allow-list, parameterized SQL with
  `sql_comment` and the fixed user messages are all unchanged (files untouched since the first review;
  tests pass). L4 is now acceptable because the M1(c) caps exist; the plan's Q9 stands. L1, L2, L3 and L5,
  I1 to I6, and the new L6 and I7 remain non-blocking follow-ups for the human to accept or schedule.

### Result
M1 is fixed and verified. There are no open Critical, High or Medium findings. L6 is a new Low: the
markdown rendering can amplify capped input into a memory blow-up that crashes the worker. The worker
recovers, so it does not hang, and L6 should be handled together with the L4 caps.

Verdict: PASS
