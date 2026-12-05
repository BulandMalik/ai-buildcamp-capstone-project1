# Test report: 20261204-phase2-docling-parser

Branch `feat/phase2-docling-parser`, uncommitted working tree reviewed (`git status`, `git diff`, new
files). Test paths below are relative to `backend/tests/`. Production code was not changed. No `.env`
file and no fixture PDF was opened; `make dev-db` and `docker compose up` were not run; no Docling model
was downloaded. To check the implementer's Docling claims I read the source of the locked
`docling_slim-2.155.0` wheel in memory, without installing it. Its sha256 matches `uv.lock`.

**Result in one line:** every acceptance criterion that can run here passes. The verdict is FAIL anyway,
because of one undocumented plan violation: the parser child calls pypdfium2 without Docling's
`pypdfium2_lock`. A new tester test pins this and fails. The fix is two lines (see Failures).

## Acceptance criteria coverage

Kinds: **unit** (runs in `make ai-test`), **integration** (`-m integration`, needs Postgres),
**docling** (`-m docling`, `make test-parser`, needs the `worker` extra, models and fixtures).
"Not verified in sandbox, needs host run" means the real Docling path never ran here.

| AC (build plan) | Test(s) | Kind | Result |
|----|---------|------|--------|
| AC1 (BP1) sit7101: 16 pages, ≥10 tables, Table 2 merged across pages 3 and 4, ≥10 figures, no footer / "Rev 1.0" | `docling/test_real_docling.py::test_sit7101_structure`; merge rule: `unit/library/test_parsing_rules.py::test_a_continued_table_becomes_one_element_on_both_pages` | docling + unit | Rule unit tests pass. **Not verified in sandbox, needs host run** (the fixture is not in the repo, the test skips). Gap: the test checks "Rev 1.0" but not the legal-footer text; the human must add the footer string, because agents may not read the fixture. |
| AC2 (BP2) page in `1..page_count`, bbox in `[0,1]`, `x0<x1`, `y0<y1` | `unit/library/test_parsing_rules.py::test_elements_without_provenance_or_outside_the_pages_are_dropped`, `unit/library/test_docling_support.py` (geometry, `test_malformed_elements_are_rejected_with_one_error_type`), `unit/library/test_isolated_parser.py::test_an_invalid_result_is_a_parse_failure[box outside]`, `unit/library/test_ingestion_parsing.py::test_cleaning_runs_before_storing`; `docling/...::test_every_element_has_a_valid_page_and_box` ×3 | unit + docling | Unit tests pass: the codec rebuilds every box through `BBox`, and `keep_valid` drops bad pages. Real files: **not verified in sandbox, needs host run**. |
| AC3 (BP3) `auto` / `off` / `force` mapping; born-digital pages give no `ocr`; OCR'd elements are `ocr` | `unit/library/test_docling_support.py::test_ocr_modes_map_to_docling_regions` (and the other option tests); `docling/...::test_born_digital_pages_produce_no_ocr_elements`; `source=ocr` via the AC4 and AC5 docling tests | unit + docling | The mapping passes, but as amended by deviation 1 (`auto` → `PDF_AWARE_LAYOUT_REGIONS`, `force` → `FULL_PAGE`, `off` or engine `off` → `do_ocr=False`). The clause "threshold = setting" **cannot be met** with Docling 2.155: this is an accepted deviation, and the **plan owner must amend AC3** (see Deviations). Born-digital and OCR source: **not verified in sandbox, needs host run**. |
| AC4 (BP4) a raster label on a digital page gets OCR text | `docling/...::test_a_raster_label_on_a_digital_page_is_read_by_ocr`; the synthetic PDF itself: `unit/library/test_parser_pdfs.py` | docling + unit | The synthetic PDF is checked (unit, pass). OCR: **not verified in sandbox, needs host run**. |
| AC5 (BP5) a fully scanned page in `auto` mode gets text | `docling/...::test_a_scanned_page_gets_text_in_auto_mode`; `unit/library/test_parser_pdfs.py` | docling + unit | As for AC4: **not verified in sandbox, needs host run**. |
| AC6 (BP6) ESD5581 Rev 10 page 2: µA, µs, Ω, RθJA, never mA, ms, W, RqJA | `unit/library/test_parsing_rules.py` (`remap_symbol`), `unit/library/test_docling_translate.py::test_symbol_fix_is_applied_through_translate_using_the_element_box`; `docling/...::test_esd5581_rev10_symbol_font_characters_are_decoded` | unit + docling | Unit tests pass. Real file: **not verified in sandbox, needs host run**. Risk: Docling's per-character `font_name` has never been observed on real data. |
| AC7 (BP7) revisions `Rev. 6` / `Rev. 10` / `Rev. 20-2`, stored and returned by `GET /api/documents/{id}` | `unit/library/test_parsing_rules.py::test_metadata_is_read_from_title_and_footers`, `::test_metadata_alternative_forms_and_absence`, `unit/library/test_ingestion_parsing.py::test_parsed_elements_and_metadata_are_stored_and_the_walk_is_in_order`, `unit/library/test_documents_api.py::test_metadata_and_progress_are_part_of_the_document`; integration `test_pg_adapters.py`, `test_api_flow.py`; `docling/...::test_revisions_are_stored_on_the_document` ×3 | unit + integration + docling | Unit tests pass. Integration not run (no Postgres). Real files: **not verified in sandbox, needs host run**. |
| AC8 (BP8) PDS3200 page 2: 200 V in VRRM, VRWM, VR; RθJA rows carry notes 6, 7, 8 | `unit/library/test_parsing_rules.py` (span expansion, `parse_notes`, `attach_footnotes`), `unit/library/test_docling_translate.py` (spanning cells); `docling/...::test_pds3200_spanning_values_and_row_notes` (**strengthened by the tester**) | unit + docling | Unit tests pass. Real file: **not verified in sandbox, needs host run**. The docling test used to check only that the RθJA rows had *some* note (`n[:1]` of the note text). It now checks that footnotes 6, 7 and 8 exist on page 2 and that each one is attached to a RθJA row. |
| AC9 (BP9) timeout kills the child; document `failed` with the fixed message; job final; `ingestion.stage.runs{parse,failure,ParseTimeoutError}` | `unit/library/test_isolated_parser.py::test_a_child_that_runs_too_long_is_killed_and_reported_as_a_timeout`, `::test_a_timed_out_child_s_grandchildren_are_killed_too`, `unit/library/test_ingestion_parsing.py::test_timeouts_and_crashes_fail_the_document_at_once_and_are_not_retried[timeout]`, `::test_the_timeout_message_names_whole_minutes`, **new** `unit/library/test_ingestion_isolated.py::test_a_hanging_child_is_killed_and_the_document_fails_with_the_timeout_message` (real `IsolatedParser` with a hanging child, through `ProcessNextJob`) | unit | **pass** |
| AC10 `stage_progress` reports pages while parsing; walk `queued→parsing→indexing→ready` | `unit/library/test_ingestion_parsing.py::test_progress_is_saved_while_parsing_with_the_job_tid`, `::test_parsed_elements_and_metadata_are_stored_and_the_walk_is_in_order`, `::test_odd_progress_numbers_from_a_parser_are_clamped_not_fatal`, `unit/library/test_document_lifecycle.py::test_progress_is_reported_while_parsing_and_cleared_by_every_other_step`; integration progress round trip | unit (+ integration) | **pass** (unit). Integration not run. |
| AC11 `GET /api/documents/{id}/elements`: `page` and `kind` filters, unknown id 404, bad page/kind 422 | `unit/library/test_documents_api.py::test_elements_are_listed_in_reading_order_with_boxes`, `::test_elements_can_be_filtered_by_page_and_kind`, `::test_bad_element_filters_are_422` ×6 (`banner`, empty, `text,`, `page=0`, `page=x`, 300 chars), `::test_elements_of_an_unknown_document_are_404` (also: malformed id is 422); `unit/test_wiring.py::test_documents_routes_are_mounted`; integration `test_api_flow.py` | unit (+ integration) | **pass**. Reviewed: there is no `limit`/`offset`, so the endpoint is unpaginated as Q9 says. |
| AC12 Docling only in the worker's child process; no API keys in its env; API image without Docling; worker image parses offline | `unit/library/test_isolated_parser.py::test_the_child_environment_has_no_credentials` (`*_KEY`, `DATABASE`, `SECRET` absent), `::test_child_environment_keeps_only_the_allow_list`, `unit/test_wiring.py::test_the_parser_runs_as_a_child_process_and_the_api_never_imports_docling`; Dockerfile reviewed | unit + static | Child env and no Docling import in the API process: **pass**. A mutation that passes the unscrubbed environment is killed. API image: the `api` target runs `uv sync --no-dev` without `--extra worker`, so there is no Docling (static review). Worker image build and offline parse: **not verified in sandbox, needs host run** (`docker compose build worker`, then `make test-parser` inside the image with the network off). |
| AC13 KPIs asserted with `RecordingTelemetry`; child logs carry the job's app_tid; all new SQL through `sql()` | `unit/library/test_ingestion_parsing.py::test_parse_kpis_pages_and_elements_are_recorded_without_ids`, `::test_timeouts_and_crashes_...`, `::test_document_deleted_while_parsing_...` (`outcome=cancelled`), **new** `unit/library/test_ingestion_isolated.py::test_the_child_converts_with_the_jobs_app_tid_bound`, `unit/library/test_sql_comment_usage.py` (AST, all `postgres/*.py` including the new `elements.py` with `executemany`); integration recording cursor | unit (+ integration) | **pass** (unit). The new app_tid test kills the mutation "child does not bind the tid". The recording-cursor half needs Postgres and was not run. |
| AC14 `make ai-test` green without the `worker` extra (architecture tests, coverage ≥80%) | `make ai-test` | unit | Before the tester's tests: **green**, 462 passed, 93.04%. With them: **red**, 1 failure, which is the plan violation below. It turns green once `converter.count_pages` takes the lock. |

Build-plan Phase 2 criteria BP1 to BP9 map one to one onto AC1 to AC9 above. BP3 ("OCR runs only on
raster regions above `bitmap_area_threshold`") cannot be met as written with Docling 2.155 (see
Deviations).

### Specific checks requested by the orchestrator
| Check | Result |
|-------|--------|
| Untrusted PDFs parsed only in the worker child | Pass. `IsolatedParser` runs `parse_child` as a subprocess (an argv list, `start_new_session`). The worker parent does no PDFium or Docling work, and `test_wiring` shows that the API process never imports `docling` or `converter`. Still open, as an accepted Phase 1 deferral (S2): the API runs `PdfiumInspector` on uploads, under `PDFIUM_LOCK`. |
| Timeout kills the child; a crash fails the document without killing the worker | Pass. New `test_a_crashing_child_fails_its_document_and_the_worker_goes_on`: a real child kills itself with SIGKILL (what an out-of-memory kill looks like). The document becomes `failed` with "the PDF could not be parsed", the job is final after 1 attempt, and the same `ProcessNextJob` then makes the next document `ready`. The existing tests also cover grandchildren being killed and the timeout. |
| Child env has no API keys | Pass (see AC12). |
| `sql()` / `sql_comment` rules for all new SQL | Pass. The AST test covers `postgres/elements.py` (`execute`, `executemany`) and `documents.py` `update`. |
| PDFium lock wherever pypdfium2 is used | **Fail.** `library/adapters/outbound/docling/converter.py:66` (`count_pages`) calls `pdfium.PdfDocument` with no lock. The plan says "Any direct pypdfium2 use in this process takes Docling's own pypdfium2 lock", and Docling 2.155 exposes `docling.utils.locks.pypdfium2_lock`, which its backends use. `inspector.py` (API) is correctly locked. The new test `unit/library/test_pdfium_lock_usage.py` pins this. |
| Migration 0002 forward-only, 0001 untouched | Pass. `git diff -- db/migrations/0001*` is empty. 0002 is additive only (`ADD COLUMN IF NOT EXISTS`, `CREATE TABLE/INDEX IF NOT EXISTS`, FK `ON DELETE CASCADE`, `CHECK` constraints on kind and source). |
| Elements endpoint unpaginated, `page` and `kind` filters, 404 | Pass (see AC11). |
| `ingestion.elements` in `shared/kpis.py`, no ids in labels | Pass. `INGEST_ELEMENTS{kind, source}` is in the catalog, and the label values are checked against the document id and tid. |
| Architecture tests (layers, context isolation) | Pass (`tests/architecture`, 32 passed together with the SQL AST test). |
| Docling tests skipped by default; `make test-parser` exists | Pass. `addopts = -m 'not integration and not docling'` means 12 are deselected by default. `-m docling` runs them, and they skip with "needs the worker extra". The `make test-parser` target exists (`uv run --extra worker pytest -m docling tests/docling`). |
| NUL stripping covered | Pass. Unit `test_parsing_rules.py` (text, label, section path, table cells, notes), **new** worker-level `test_nul_characters_never_reach_storage_or_metadata` (it kills the mutation that removes `strip_nul` from `_clean`; the revision is still read), and an integration NUL test. |
| Stale progress cleared on failure | Pass. `test_document_lifecycle.py` asserts that `mark_failed` clears progress (it kills the mutation that removes it). **New** worker-level check in the hanging-child test: progress `1/4` was saved while parsing, and the failed document has `progress is None`. |
| Timeout message wording | Pass: "parsing took longer than N minutes and was stopped", or "1 minute" when N is 1, which matches the plan's `PARSE_TIMEOUT` text. Minor: N is rounded up (`ceil`), so a 90 s limit reads "longer than 2 minutes" although the parse was stopped at 1.5 minutes. This is harmless with the default of 1200 s; rounding down would always be accurate. |

## Edge cases covered
- PDF with no text and OCR off: `ready` with zero elements and a success KPI (`test_a_pdf_without_text_is_ready_with_zero_elements_not_failed`).
- Document deleted mid-parse: a progress `update()` returns False, the child is killed, the job completes, the KPI says `cancelled`, and the row is not re-created. Deleted before the elements are stored: the FK error becomes `DocumentGoneError` (Pg) or the fake equivalent, and the job completes.
- A re-queued ready document has its elements replaced, not appended.
- Parser page count wins over the upload count (a mismatch is logged). Odd progress numbers are clamped.
- Bad child output: exits 0 without a result, non-JSON, unknown kind, box outside `[0,1]`: all become `ParseFailedError`. A missing executable is not swallowed. The temp work directory is removed. `timeout_s < 1` is refused.
- Child entry point: a missing PDF exits 2; bad options or the `vision_llm` engine exit 1; a conversion error exits 1 and writes no result.
- Startup refuses `vision_llm` and `azure_document_intelligence` with "not available yet".
- Non-final parser errors still use the retry budget; timeout and crash are final on the first attempt (a mutation that makes crashes retryable is killed).

## Command output (summary)
```
backend/.venv/bin/python -m ruff check .            All checks passed!
backend/.venv/bin/python -m ruff format --check .   127 files already formatted
backend/.venv/bin/python -m mypy .                  Success: no issues found in 126 source files
pytest --cov --cov-fail-under=80 (default markers)
  before tester tests:  462 passed, 0 failed, 0 skipped, 43 deselected; coverage 93.04%
  after tester tests:   470 passed, 1 failed, 0 skipped, 43 deselected; coverage 93.04%
    FAILED unit/library/test_pdfium_lock_usage.py::test_every_pypdfium2_call_holds_a_pdfium_lock[library/adapters/outbound/docling/converter.py]
    (43 deselected = 31 integration + 12 docling)
make ai-test (outside the sandbox: vitest needs frontend/.env), before the lock test
  exit 0: backend as above, frontend typecheck pass, frontend tests 6 passed
  (frontend/tsconfig.tsbuildinfo, rewritten by the run, was restored with git checkout)
make ai-check                                        exit 0 (wrappers in sync)
pytest tests/architecture + test_sql_comment_usage   32 passed
pytest -m docling tests/docling                      12 skipped ("needs the worker extra")
pytest -m integration --collect-only                 31 collected; NOT run
pg_isready -h 127.0.0.1 -p 5432 / nc -z              no response, so integration was not run (not started, as instructed)
Flakiness: test_isolated_parser + test_ingestion_isolated + test_ingestion_parsing + test_wiring, 3 runs: 54 passed each time
Mutations (throwaway copy in /tmp without .env* or fixtures, deleted afterwards):
  strip_nul removed from _clean        killed (new NUL test)
  ParseFailedError made retryable       killed (new crash test)
  child not killed in finally           killed
  child env not scrubbed                killed (test_the_child_environment_has_no_credentials)
  child does not bind app_tid           killed (new app_tid test)
  mark_failed keeps progress            survives the worker test (requeue() in the failure path also clears it); killed by test_document_lifecycle
```

## Tests added or changed by the tester
- **New** `unit/library/test_ingestion_isolated.py` (4 tests, pass): a crashing child through the worker, after which the worker goes on (AC9, AC12); a hanging child through the worker, with the timeout message, no stale progress, the child killed, and the KPI (AC9, AC10); NUL never reaches storage or metadata; the child converts with the job's app_tid bound (AC13).
- **New** `unit/library/test_pdfium_lock_usage.py` (5 tests, **1 fails by design**): AST check that every pypdfium2 call in `src/` runs under `PDFIUM_LOCK` or `pypdfium2_lock`, directly or through a helper called only under the lock, plus a self-test of the checker.
- **Strengthened** `docling/test_real_docling.py::test_pds3200_spanning_values_and_row_notes` (AC8): it now asserts that footnotes 6, 7 and 8 exist on page 2 and that each one is attached to a RθJA row. It was not run (docling).

## Failures
1. `unit/library/test_pdfium_lock_usage.py::test_every_pypdfium2_call_holds_a_pdfium_lock[library/adapters/outbound/docling/converter.py]`
   - Expected: no unlocked pypdfium2 call. Actual: `[66]`, i.e. `count_pages()` calls `pdfium.PdfDocument(str(pdf_path))` (and `len`/`close`) without a lock.
   - Cause: this is a plan violation, and it is not documented. The plan's Design says "Any direct pypdfium2 use in this process takes Docling's own pypdfium2 lock". `02-implementation.md` instead says "PDFium lock untouched (the parser's pypdfium2 use is in the child process)", which does not address the rule. Today's risk is low, because `count_pages` runs before any Docling conversion starts. The rule exists so that a later change, such as counting per batch or a renderer in Phase 2b, cannot race Docling's own pypdfium2 threads.
   - Fix for the implementer: `from docling.utils.locks import pypdfium2_lock` (verified to exist in docling-slim 2.155.0, `docling/utils/locks.py`, and used by 6 Docling modules), then wrap the body of `count_pages` in `with pypdfium2_lock:`. Also correct the sentence in `02-implementation.md`.

## Deviations from the plan (reviewed)
| Deviation | Assessment |
|-----------|------------|
| 1. No `bitmap_area_threshold` and no `PROCUREMENT_OCR_BITMAP_AREA_THRESHOLD` | **Acceptable deviation, not a plan violation.** Plan step 1 was a spike to "confirm Docling 2.155 names for `bitmap_area_threshold`/`force_full_page_ocr`", so the plan expected the names might differ. I checked the locked wheel: there is no `bitmap_area_threshold` anywhere. OCR regions come from `OcrMode` (`PDF_AWARE_LAYOUT_REGIONS`, described as "eliminate those clusters that contain exclusively text PDF cells", and `FULL_PAGE`). The implementation keeps the plan's intent: born-digital text is not OCR'd, and bitmap or text-less regions are. One correction to the notes: `force_full_page_ocr` does still exist in 2.155, but only as a deprecated alias for `mode=OcrMode.FULL_PAGE`. The code uses the non-deprecated form, which is right. **Needs a plan-owner decision:** amend AC3 to "`auto` maps to `do_ocr=True` with `OcrMode.PDF_AWARE_LAYOUT_REGIONS`; `force` maps to `OcrMode.FULL_PAGE`; `off` or engine `off` disables OCR". |
| 1a. Docs still describe the threshold | **A doc inconsistency that must be fixed before the PR.** `docs/build-plan.md:100` (BP3: "raster regions above `bitmap_area_threshold`") and `docs/architecture.md:527` ("embedded bitmaps over 5% of the page") describe behaviour that the pinned Docling cannot provide. A future tester reading BP3 as the phase minimum would fail it. These are the only remaining references (`.env.example` and `settings.py` are clean). Suggested wording for both: "OCR runs only on layout regions that hold no text-layer text (Docling `OcrMode.PDF_AWARE_LAYOUT_REGIONS`)". |
| 2. RapidOCR `backend="torch"` | Acceptable: it avoids a new `onnxruntime` dependency. Risk: the torch-backend model files have not been checked offline. Host run needed. |
| 3. Explicit `docling-tools models download layout tableformer rapidocr code_formula` | Acceptable (plan Q7). Host build plus an offline run needed. |
| 4. Added `strip_nul`, `mark_failed` clears progress, "1 minute" singular | Acceptable, and all three are tested (see the checks table). Minor: the `Document.progress` field comment in `models.py` says "(and kept on failure)", which contradicts the code; fix the comment. |
| 5. Elements endpoint has no table grid | Acceptable: it matches the plan's response shape. |
| 6. `converter.py` 0% unit coverage | Acceptable (the plan's risk section expected it). Total coverage is 93.04%. |
| Undocumented: unlocked pypdfium2 in `converter.count_pages` | **Plan violation.** See Failures. |

## Gaps
- **Real Docling never ran** (12 docling tests, plus AC1 and AC3 to AC8 on real files). Host instruction: `cd backend && uv sync --extra worker`, put `sit7101.pdf`, `esd5581-rev6.pdf`, `esd5581-rev10.pdf` and `pds3200.pdf` in `backend/tests/fixtures/`, then run `make test-parser`. Add the sit7101 legal-footer string to `test_sit7101_structure` (agents cannot read the fixture). Expect AC6 and AC8 assertions to need tuning against real Docling output.
- **Worker image not built** (AC12 offline part). Host instruction: `docker compose build worker`, then run `make test-parser` (or one parse) inside the image with `--network none`. If a scanned page fails offline, add the RapidOCR torch model flags to the Dockerfile download line.
- **Integration suite not run** (31 tests). Postgres was not reachable on 5432 and was not started. The implementer reports 31 passed on a throwaway Postgres 16 (not the `pgvector/pgvector:pg17` image). Host instruction: `make dev-db` (with the stack's `db` stopped), then `make test-integration`.
- `make ai-security` was not run (that is the security gate).
- AC3's born-digital check uses only `esd5581-rev6.pdf`; the other fixtures could be added once their raster content is known.

### Notes (not blockers)
- The final `start_indexing` and `mark_ready` saves use `save()` (an upsert), not `update()`. If the document is deleted after `elements.replace` and before those saves, the row would be re-created. The window is narrow; this was also Phase 1 behaviour, and the plan required `update()` only for progress saves. Worth a look by security or Phase 3.
- `build_library` builds `IsolatedParser` in the API process too, so an unsupported OCR engine also stops the API, not only the worker (plan Q4 says worker). It is harmless and arguably clearer.
- `docling_core` emits a `DeprecationWarning` ("ListItem parent must be a list group") in `test_docling_translate.py::test_text_kinds_boxes_pages_and_empty_text`. This is test-data shape only.

Loop 1 verdict (superseded by Loop 2 below): FAIL

---

## Loop 2 re-test

Re-run after the loop 1 fixes (`02-implementation.md`, "Loop 1 fixes") and the owner's AC3 amendment
(`01-plan.md`, line "- [ ] AC3"). Production code was not changed by the tester, and no test was
changed or loosened in this loop. No `.env` file or fixture PDF was opened; `make dev-db`,
`docker compose up` and model downloads were not run. Real Docling, the worker image and the
integration suite were not run here (host-run items, below).

### Verification of the requested items

| # | Item | Result |
|---|------|--------|
| 1 | Loop 1 blocker | **Fixed.** `converter.py` `count_pages` now runs the whole open, `len` and `close` inside `with pypdfium2_lock:` (`from docling.utils.locks import pypdfium2_lock`). `unit/library/test_pdfium_lock_usage.py` is unchanged since loop 1 (same 5 tests, same checker, `LOCK_NAMES` still `PDFIUM_LOCK`/`pypdfium2_lock`) and passes, including `[library/adapters/outbound/docling/converter.py]` and the checker self-test that proves an unlocked call is caught. |
| 2 | AC1 footer check | **Present, skips when absent.** `tests/docling/test_real_docling.py::test_sit7101_structure` asserts no "Rev 1.0", no `PAGE_FURNITURE` element, and no non-table text of 40+ characters repeated on 3+ pages (the footer is found by what it is, since agents may not read the fixture). `fixture_path("sit7101.pdf")` is the first call in the test, so it skips when the file is missing; the whole module also skips without the worker extra (`-m docling`: 12 skipped). It was not run. The literal footer string is still an owner follow-up. |
| 3 | AC3 amended and testable | **Pass.** `unit/library/test_docling_support.py::test_ocr_modes_map_to_docling_regions` passes (`auto` -> `do_ocr=True`, `OCR_REGIONS`; `force` -> `OCR_FULL_PAGE`), and `test_ocr_is_off_when_the_mode_or_the_engine_is_off` covers `off` and engine `off`. `docs/build-plan.md` BP3 (line ~100) reads "overlap a bitmap or hold no text-layer text (Docling `OcrMode.PDF_AWARE_LAYOUT_REGIONS`)... `force` maps to `OcrMode.FULL_PAGE`, `off` or engine `off` disables OCR... Docling 2.155 has no bitmap-area threshold", which matches the code and the amended AC3. `docs/architecture.md:527` says the same and ends "expected to cover pages with no text layer, **to be verified on a host run**": it is not stated as verified. A repo search for `bitmap_area`, `BITMAP_AREA`, "bitmap area" and "5% of the page" finds nothing in code, settings, `.env.example` or docs. The only hits are historical or in run files: `01-plan.md` Design line 52 and step 1 (the pre-amendment design text), `02-implementation.md` deviation 1 and open items, and the loop 1 part of this report. |
| 4a | Stale `Document.progress` comment | **Not fixed.** `models.py:79` still says "only while parsing (and kept on failure)", but `mark_failed` clears progress (tested). Non-blocking follow-up: change the comment to "only while parsing; cleared by every other transition". |
| 4b | Timeout message rounding | **Not fixed.** `ingestion.py:75` still uses `math.ceil`, so a 90 s limit reads "longer than 2 minutes". It is harmless at the 1200 s default. Non-blocking follow-up: round down (`max(1, timeout_s // 60)`), or say "seconds" below 2 minutes. |
| 5 | Earlier passes | All hold (commands below). |
| 6 | Host-run items | Marked below; no AC that needs the real path is marked as passed. |

Extra finding (non-blocking, owner's file): `01-plan.md` Design line 52 still describes `bitmap_area_threshold` and `PROCUREMENT_OCR_BITMAP_AREA_THRESHOLD`. It contradicts the amended AC3, and the AC wins. Optionally edit the Design line, so that nobody reads it as the target.

### Commands and results (from `backend/`, venv python, sandbox)

```
python -m ruff check .                         All checks passed!
python -m ruff format --check .                128 files already formatted
python -m mypy .                               Success: no issues found in 126 source files (strict)
make ai-check (repo root)                      exit 0 (wrappers in sync)
python -m pytest --cov --cov-fail-under=80     471 passed, 0 failed, 0 skipped, 43 deselected
                                               (31 integration + 12 docling); coverage 92.97%
                                               "Required test coverage of 80% reached" (gate unchanged at 80)
python -m pytest -m docling tests/docling -rs  12 skipped ("needs the worker extra"), 0 failed
python -m pytest -m integration --collect-only 31 collected, not run
pytest test_pdfium_lock_usage.py + test_ocr_modes_map_to_docling_regions   6 passed
```

Counts for the default unit run: **passed 471, failed 0, skipped 0, deselected 43** (1 warning:
the known docling_core deprecation in test data). Compared with loop 1 (470 passed, 1 failed), the
lock test now passes. The frontend half of `make ai-test` needs `frontend/.env`, which the tester may
not open, so it was not re-run. It passed in loop 1 and no frontend file has changed since (`git status`
shows no `frontend/` changes).

### Acceptance criteria, final status

"Verified" means the test ran here and passed. "Host run" means the real Docling, image or Postgres path
did not run here. The command is below.

| AC | Status |
|----|--------|
| AC1 | Merge rule verified (unit). Real sit7101 (16 pages, >=10 tables, Table 2 merged, >=10 figures, footer check): **needs host run** (H1; the fixture is not in the repo). |
| AC2 | Verified (unit: `keep_valid`, codec, geometry). Real files: **needs host run** (H1). |
| AC3 | Amended mapping **verified** (unit). Born-digital no-OCR and `source=ocr` on real pages: **needs host run** (H1). |
| AC4 | Synthetic PDF verified (unit). OCR of the raster label: **needs host run** (H1). |
| AC5 | Synthetic PDF verified (unit). OCR of the scanned page: **needs host run** (H1). |
| AC6 | `remap_symbol` and translate verified (unit). Real ESD5581 Rev 10: **needs host run** (H1). |
| AC7 | Rules, storage and API verified (unit). Real revisions and Postgres round trip: **needs host run** (H1, H3). |
| AC8 | Span expansion, notes and footnotes verified (unit). Real PDS3200: **needs host run** (H1). |
| AC9 | **Verified** (unit, including a real hanging child through the worker). |
| AC10 | **Verified** (unit). Postgres progress round trip: H3. |
| AC11 | **Verified** (unit via the API test client). Postgres-backed run: H3. |
| AC12 | Child env without keys and no Docling import in the API: **verified** (unit). API image has no Docling: verified by static review of the Dockerfile. Worker image build and offline parse: **needs host run** (H2). |
| AC13 | **Verified** (unit; AST `sql()` check). The Postgres recording cursor: H3. |
| AC14 | **Verified** (471 passed, 92.97%, ruff, mypy, `ai-check`). Frontend steps not re-run, see above. |

### Host-run items, with exact commands

- **H1, real Docling (AC1 to AC8):** `cd backend && uv sync --extra worker`; put `sit7101.pdf`, `esd5581-rev6.pdf`, `esd5581-rev10.pdf` and `pds3200.pdf` in `backend/tests/fixtures/`; then, from the repo root, `make test-parser` (this runs `uv run --extra worker pytest -m docling tests/docling`). The AC6 and AC8 assertions may need tuning to real Docling output.
- **H2, worker image (AC12):** `docker compose build worker`, then run `make test-parser` (or one parse) inside that image with `--network none`. If a scanned page fails offline, add the RapidOCR torch model flags to the `docling-tools models download` line in `backend/Dockerfile`.
- **H3, integration suite (31 tests):** `make dev-db` (with the stack's `db` stopped), then `make test-integration`.
- `make ai-security` is the security gate and was not run by the tester.

### Non-blocking follow-ups

1. Fix the `Document.progress` comment (`models.py:79`).
2. Round the timeout minutes down, or use seconds (`ingestion.py:75`).
3. Update `01-plan.md` Design line 52 (the bitmap threshold wording).
4. Add the literal sit7101 legal-footer string to `test_sit7101_structure` (the owner, who can read the fixture).
5. From loop 1, still open: the final `start_indexing` and `mark_ready` saves use `save()`, which upserts (a security or Phase 3 look).

Every sandbox-verifiable item passes, and every AC is either verified or marked above as needing a host run with exact commands.

Verdict: PASS
