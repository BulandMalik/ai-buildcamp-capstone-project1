# Implementation notes: 20261204-phase2-docling-parser

Branch `feat/phase2-docling-parser`. Nothing committed (left in the working tree for the tester).

## Result in one paragraph

Steps 1 to 9 of the plan are implemented. The unit gate is green (462 passed, 43 deselected,
coverage 93.04%, ruff, ruff format, mypy strict all clean; `make ai-test` also runs the frontend
checks, which pass). Because a local Postgres 16 binary was available, the 31 integration tests were
run for real against a throwaway cluster in `/tmp` (not Docker): all pass. **Not verified, because
Docling and its models could not be installed or run in the sandbox:** the real conversion
(`converter.py`), the `tests/docling/` suite, the Docker worker image build, and every acceptance
criterion that depends on how Docling reads the real datasheets (AC1, AC3 to AC8 on real files).

## Files changed

| File | Change |
|------|--------|
| `backend/pyproject.toml`, `backend/uv.lock` | dev dep `docling-core==2.108.0` (translation tests, no PyTorch); `docling` pytest marker, skipped by default; mypy override for `docling_core`. `uv.lock` edited by hand (two lines) because `uv add`/`uv lock` could not run in the sandbox without churning ~94 unrelated lines; `uv lock --check` passes |
| `backend/src/procurement_app/shared/kpis.py` | `INGEST_ELEMENTS{kind, source}` added to the catalog first |
| `library/domain/models.py` | `DocumentMetadata`, `ParseProgress`, `Document.metadata/progress`, `report_progress`, `start_indexing(page_count, metadata)`, `ElementKind.FOOTNOTE`, `TableData`, `Element.table`, `StoredElement` |
| `library/domain/parsing.py` (new) | `remap_symbol`, `extract_metadata`, `drop_page_furniture`, `merge_continued_tables`, `parse_notes`, `attach_footnotes`, `strip_nul`, `keep_valid` |
| `library/domain/element_json.py` (new) | element/box/table JSON with validation through the domain constructors |
| `library/application/ports.py` | `DocumentParser.parse(path, on_progress)`, `ParseTimeoutError`, `ParseFailedError`, `DocumentGoneError`, `DocumentRepository.update`, `ElementRepository` |
| `library/application/ingestion.py` | `ProcessNextJob(documents, queue, parser, elements, blobs, telemetry, *, max_attempts)`: parse with progress, clean, store, metadata, KPIs, timeout/crash final, deletion mid-parse handled |
| `library/application/documents.py` | `ListElements` |
| `library/adapters/outbound/docling/` (new) | `isolated.py`, `options.py`, `codec.py`, `geometry.py`, `translate.py`, `converter.py` |
| `library/adapters/outbound/postgres/{documents,elements}.py` | metadata/progress columns and `update`; `PgElementRepository` (all SQL through `sql()`) |
| `db/migrations/0002_parsing.sql` (new) | metadata columns, `elements` table, index |
| `library/adapters/inbound/http.py` | `GET /api/documents/{id}/elements?page=&kind=`; `DocumentOut` gains `metadata` and `progress` |
| `bootstrap/parse_child.py` (new), `container.py`, `main.py` | child entry point; wiring (`IsolatedParser`, `PgElementRepository`, `ListElements`) |
| `backend/Dockerfile` | worker target: `tesseract-ocr` + `tesseract-ocr-eng`, explicit model download, `HF_HUB_OFFLINE=1`; api target unchanged |
| `backend/.env.example` | OCR engine comment (`vision_llm` and `azure_document_intelligence` refuse to start for now) |
| `Makefile` | `test-parser` target |
| `backend/tests/fakes.py` | `FakeParser` (progress, error, hook), `FakeElementRepository`, `FakeDocumentRepository.update`, conformance line |
| `backend/tests/pdfs.py` | `make_raster_label_pdf`, `make_scanned_pdf` (hand-assembled PDFs; text rendered with Pillow) |
| `backend/tests/unit/library/` | new: `test_ingestion_parsing`, `test_parsing_rules`, `test_docling_support`, `test_docling_translate`, `test_isolated_parser`, `test_parser_pdfs`; updated: `test_ingestion`, `test_documents_api`, `test_document_lifecycle` |
| `backend/tests/unit/{test_fakes,test_wiring}.py` | fakes contract; unsupported OCR engine stops startup; API process never imports Docling |
| `backend/tests/integration/` | `test_pg_adapters` (elements, metadata, progress, rollback, cascade, app_tid comment on elements), `test_api_flow` (metadata, progress, elements over HTTP, fake parser) |
| `backend/tests/docling/` (new) | real-Docling tests, marker `docling`, skipped by default, fixtures skip when absent |
| `docs/codebase-guide.md`, `docs/verify/phase-2.md` (new), `docs/architecture.md`, `db/migrations/README.md`, `backend/tests/fixtures/README.md` | documentation |

## Key decisions

- **Docling runs in a child process per document** (plan Q1 default): argv list, allow-listed
  environment (no key, no database URL), `start_new_session` so the kill reaches grandchildren, JSON
  result and progress files with a size cap. The API image never imports Docling; a wiring test proves it.
- **Everything the child returns is untrusted**: decoded by a strict decoder and rebuilt through the domain
  constructors, which re-validate pages and boxes (`element_json.py`).
- **Logic lives where it is testable**: `translate.py` needs only `docling-core` and is unit-tested on
  documents built in code; `converter.py` is a thin shell around Docling.
- **Lifecycle**: `queued -> parsing -> indexing -> ready`. Progress is saved through
  `DocumentRepository.update()`, which returns False when the row is gone (a delete mid-parse stops the
  parse and completes the job without re-creating the row). Parse timeout and crash are final (not
  retried) with fixed user-safe messages; other errors retry as in Phase 1.
- **Order of cleaning** (`ProcessNextJob._clean`): NUL removal, furniture, continued tables, footnotes,
  validity filter. Metadata is read before furniture is dropped (revision and date live in footers).
- **Phase 1 behaviour kept**: `PDFIUM_LOCK` untouched (the parser child takes Docling's own `pypdfium2_lock`, see Loop 1 fixes),
  S5 reclaim cap untouched; Phase 1 tests pass (the ones that forced failure with `page_count=None` now
  force it with a failing parser).

## Deviations from plan

1. **No `bitmap_area_threshold` and no `PROCUREMENT_OCR_BITMAP_AREA_THRESHOLD` setting.** The spike
   showed Docling 2.155 has no such option (nor `force_full_page_ocr`); OCR region choice is by
   `OcrMode`: `auto` -> `PDF_AWARE_LAYOUT_REGIONS` (only regions that overlap a bitmap, hold no text-layer
   text, or contain shapes the text layer does not cover), `force` -> `FULL_PAGE`. The AC3 sentence
   "threshold = setting" therefore cannot be tested; the options test checks the mode mapping instead.
   `docs/build-plan.md` line 100 still mentions the threshold: follow-up for the human (not edited).
2. **RapidOCR uses the `torch` backend** (`RapidOcrOptions(backend="torch")`): Docling's default needs
   `onnxruntime`, which is not installed and would be a new dependency. Torch ships with Docling.
3. **Model download command**: `docling-tools models download layout tableformer rapidocr code_formula`
   (`rapidocr` is a valid model name in 2.155). The exact RapidOCR files the torch backend needs at runtime
   could not be confirmed offline: if a scanned page fails with the worker offline, add the backend/lang
   flags (`--rapidocr-backend-lang ...`, see `docling-tools models download --help`) to the Dockerfile line.
4. **Added, not in the plan**: `strip_nul` (a NUL in a PDF text layer would make Postgres reject the whole
   document; found by the integration test); `mark_failed` clears `progress` (a failed document showed a
   stale "5/16 pages"); the timeout message says "1 minute" instead of "1 minutes".
5. **`GET .../elements` does not return the table grid** (only the markdown `text`), matching the plan's
   response shape; the grid is stored in `elements.table_data` for Phase 3.
6. **`converter.py` has 0% unit coverage** (needs Docling and PyTorch); overall coverage is 93.04% with it
   included. It is exercised only by `make test-parser`.

## Verification actually run

| Check | Result |
|-------|--------|
| `ruff check .`, `ruff format --check .`, `python -m mypy .` (strict, 124 files) | clean |
| `pytest --cov --cov-fail-under=80` (unit, `make ai-test`) | **462 passed, 43 deselected** (31 integration + 12 docling), coverage **93.04%** |
| Skipped by design | 12 `docling` tests (need the `worker` extra, models and fixtures), 31 integration tests (need Postgres) |
| Integration (`-m integration`) against a local Postgres 16 in `/tmp`, not Docker | **31 passed** (migration 0002 applied, `elements` round trip, rollback on a failing row, cascade delete, progress `update` never re-creates a row, app_tid comment on every statement, upload -> worker -> elements over HTTP with a fake parser) |
| `make ai-test` frontend steps | typecheck and 6 tests pass |
| Not run | `make test-parser`, `docker compose build worker`, `make ai-security`, anything with real Docling |

The temporary Postgres cluster was stopped and deleted. `docker compose up` and `make dev-db` were not used.

## Acceptance criteria status

| AC | Status |
|----|--------|
| AC1 | Written in `tests/docling/` (skips: `sit7101.pdf` absent); **not run** |
| AC2 | Unit (`keep_valid`, codec, geometry) pass; real-file test written, **not run** |
| AC3 | Mode mapping unit-tested (see deviation 1); born-digital check written, **not run** |
| AC4, AC5 | Synthetic PDFs built and checked (`test_parser_pdfs`); OCR tests written, **not run** |
| AC6, AC8 | `remap_symbol`, spans and footnotes unit-tested on synthetic data; real-file tests written, **not run**. Char-level Symbol-font data from real Docling was never observed |
| AC7 | Metadata rules unit-tested; stored/returned over HTTP in integration; real revisions **not run** |
| AC9 | Pass (scripted child killed at the limit, fixed message, job final, KPI `ParseTimeoutError`) |
| AC10 | Pass (progress saved while parsing, order `queued, parsing, indexing, ready`) |
| AC11 | Pass (filters, 404, 422), also against real Postgres |
| AC12 | Child env and no-Docling-in-API pass in unit tests; **Docker image and offline parse not verified** |
| AC13 | Pass (KPIs asserted with `RecordingTelemetry`, no ids in labels; `test_sql_comment_usage` and the integration app_tid test) |
| AC14 | Pass |

## Follow-ups (out of scope)

- Run `make test-parser` on a host with the `worker` extra and models; assertions on table text (AC6, AC8)
  depend on how Docling reads each fixture and may need adjusting.
- Build the worker image (`docker compose build worker`) and confirm the models listed are enough offline.
- Update `docs/build-plan.md` (bitmap threshold wording) and the `PROCUREMENT_OCR_*` docs if the human wants
  a threshold-like knob (Docling has none).
- Phase 3 will use `elements.table_data` and the footnote-augmented markdown for chunking.
- `vision_llm` and `azure_document_intelligence` OCR engines stop startup with a clear error until supported.

## Loop 1 fixes

Fixes only for the blockers in `03-test-report.md` (verdict FAIL).

| # | Change | Covered by |
|---|--------|------------|
| 1 | `library/adapters/outbound/docling/converter.py`: `count_pages` now runs under `with pypdfium2_lock:` (`from docling.utils.locks import pypdfium2_lock`, Docling's own lock, present in the locked 2.155). The whole open, `len` and `close` sit inside the lock. It is the only pypdfium2 use in the parser child; the other pypdfium2 module is `pdfium/inspector.py` (API), which already holds `PDFIUM_LOCK`. The sentence in "Key decisions" that said the PDFium lock was untouched was corrected. | `unit/library/test_pdfium_lock_usage.py` (5 passed, not changed) |
| 2 | `tests/docling/test_real_docling.py::test_sit7101_structure` (AC1): now asserts that no element contains "Rev 1.0", that no element is `PAGE_FURNITURE`, and that no element text of 40+ characters (non-table) repeats on 3 or more pages. The test stays skipped when `sit7101.pdf` is absent (and without the worker extra). | `docling` test, skipped here; not run (needs host run) |

Judgement call for item 2: the exact legal-footer string is not in the plan, the docs or the code, and agents may
not read the fixture. So the test finds the footer by what it is (a long text printed on every page) and does not
hard-code its wording. The owner can add the literal string once known, as an extra assertion.

Verification: `ruff check`, `ruff format --check`, `mypy .` (strict) clean; `backend/.venv/bin/python -m pytest
--cov --cov-fail-under=80`: **471 passed, 43 deselected** (31 integration + 12 docling), coverage **92.97%**
(gate stays at 80%); `make ai-check` exit 0. No Docker, `make dev-db` or model download.

### Open items for the owner (not changed, as instructed)

1. **AC3 wording** in `01-plan.md` and the build plan (BP3): "threshold = setting" cannot be met with Docling 2.155. Suggested:
   "`auto` maps to `do_ocr=True` with `OcrMode.PDF_AWARE_LAYOUT_REGIONS`; `force` maps to `OcrMode.FULL_PAGE`;
   `off` or engine `off` disables OCR".
2. **Docs that still describe the bitmap threshold**: `docs/build-plan.md:100` (BP3, "raster regions above
   `bitmap_area_threshold`") and `docs/architecture.md:527` ("embedded bitmaps over 5% of the page"). Suggested
   wording for both: "OCR runs only on layout regions that hold no text-layer text (Docling
   `OcrMode.PDF_AWARE_LAYOUT_REGIONS`)".

Minor items from the tester's notes, not fixed (outside the blocker list): the `Document.progress` comment in
`models.py` says "(and kept on failure)" although `mark_failed` clears it; the timeout message rounds minutes up.

## Loop 2 fixes (M1)

Fix for finding M1 in `04-security-review.md` only. After the parse child returns, the worker parent ran
the cleanup steps and metadata extraction on untrusted output with no time limit, and some steps were
superlinear. (The review gives the part-family regex as `docling/parsing.py:90`; it is in
`library/domain/parsing.py`.)

| File | Change |
|------|--------|
| `library/domain/parsing.py` | (a) `_PART_FAMILY` is now `\b([A-Z]{1,6}\d{3,12}[A-Z0-9-]{0,24})\b` (was `\d{3,}[A-Z0-9-]*`, which backtracks quadratically). (a') The review says to check the other metadata regexes the same way: `_DOC_NUMBER_LABELLED` had `\s*:?\s*`, two adjacent whitespace runs, which was quadratic too (1.4 s on 20k spaces). It is now `\s*(?::\s*)?`, which matches the same strings. The other regexes (revision, dates, notes, row note refs, furniture key) were measured on 100k-character inputs and are linear, so they are unchanged. (b) `merge_continued_tables` is one pass: it keeps the parts of the last table, and each chain is joined once (`_join_parts`). Before, it scanned back for the last table and called `index()` for every element, and it re-rendered the growing markdown and re-concatenated rows and provenance on every continued page. Behaviour is the same: the first part sets the label and header, the last part sets the page, and a table kind without a grid still breaks the chain. (c') `strip_nul` keeps elements that contain no NUL as they are, instead of rebuilding every element with `replace()`. It is linear either way, but it took 0.44 s for 200k elements and ingestion calls it twice; without this, the regression test was at 1.3 s, over the 1 s target. |
| `library/adapters/outbound/docling/codec.py` | (c) `MAX_ELEMENTS = 200_000` and `MAX_ELEMENT_TEXT_CHARS = 100_000`, module constants next to `MAX_RESULT_BYTES` (the existing convention for codec limits). `decode_result` checks the element count before it decodes any element, then checks every string (text, label, each section heading, each table header, row and note cell) against the length cap. Both raise `InvalidParseResultError`, which `IsolatedParser` turns into `ParseFailedError`: the user sees the fixed `PARSE_FAILED` message, and the detail goes to `jobs.last_error` and the logs. The messages give counts and sizes only (`element 12 has a text of 150000 characters; the limit is 100000`), never PDF text. |
| `tests/unit/library/test_parsing_rules.py` | Part family read from the `ESD5581`, `PDS3200-13` and `SIT7101AI-23` headings. A runaway token gives no family, and a 42-character ID at the bound still matches. Four labelled document-number forms (with and without the colon). A table over three pages merges into one, and a table kind without a grid breaks the chain. NUL found only in a table cell or a section heading is still removed. |
| `tests/unit/library/test_docling_support.py` | The default caps are at least 200k and 100k. The element-count cap accepts exactly the limit and rejects one more. The length cap is tested for text, label, section heading, header cell, row cell and note cell, with an exact message that contains no element text. |
| `tests/unit/library/test_ingestion_parsing.py` | `test_cleanup_and_metadata_stay_fast_on_a_hostile_parse_result`: 200,000 elements, including a 1,000,000-character heading, a 99,000-space labelled-number text, and a table continued over 99,999 pages with text in between. It times `extract_metadata(strip_nul(...))` plus `ProcessNextJob._clean`, in the same order as `_ingest`, against `CLEANUP_BUDGET_S = 2.0`. It has no marker, so it runs in the default unit suite. |

**Behaviour change to note (a).** Existing tests expect only `ESD5581`, so none depends on the wider match, and
none was changed. The new pattern differs from the old one only for tokens with more than 12 digits after the
letters, or more than 24 characters after the digits. Such a token now gives **no** part family; before, the
whole token was returned. Real part numbers are far shorter, and `part_family` is now at most 42 characters
(it was unbounded).

**Timings** (this laptop, `backend/.venv` Python 3.13):

| Input | Before | After |
|-------|--------|-------|
| `extract_metadata`, heading `A` + 25k / 50k digits + `a` | 1.85 s / 6.76 s | 0.001 s / 0.002 s |
| same, 1,000,000-character heading | about 45 min (extrapolated) | 0.041 s |
| `extract_metadata`, `Document No` + 20k / 100k spaces | 1.42 s / about 35 s (extrapolated) | 0.001 s / 0.007 s |
| `merge_continued_tables`, 1 table + 10k / 20k text elements | 0.58 s / 2.33 s | 0.002 s (20k), 0.004 s (40k), 0.019 s (200k) |
| `merge_continued_tables`, one table continued over 100k pages | quadratic (not measured) | 0.051 s |
| `strip_nul`, 200k clean elements | 0.44 s | 0.06 s |
| Regression scenario (200k elements, metadata + `_clean`) | hours (extrapolated) | 0.51 to 0.55 s timed; the whole test takes 1.35 to 1.45 s including building the input (5 runs) |

**Verification** (from `backend/`): `ruff check .`: all checks passed. `ruff format --check .`: 128 files already
formatted. `mypy .` (strict): no issues in 126 source files. `pytest --cov --cov-fail-under=80`:
**489 passed, 43 deselected** (integration and docling markers, not run), coverage **93.16%** (gate unchanged at 80%).
`codec.py` 100% and `domain/parsing.py` 99%; the one partial branch is in `parse_notes`, which this loop did not
touch. `make ai-check` from the repo root: exit 0. No Docker, `make dev-db`, Docling run or model download.

**Not changed (follow-ups, outside M1):**
- `merge_continued_tables` still raises `IndexError` on a table element with empty provenance. It fails the job
  and does not hang, as before.
- `decode_result`'s generic `invalid parser result: {exc}` can include a child-supplied enum value (for example an
  unknown `kind`) in `jobs.last_error`, truncated to 500 characters. It is not shown to the user.
- L1 to L5 and I1 to I6 from the review are untouched.
