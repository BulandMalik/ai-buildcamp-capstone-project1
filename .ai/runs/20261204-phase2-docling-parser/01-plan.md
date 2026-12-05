# Plan: Phase 2, parsing with Docling (+ OCR engines)

- Run ID: 20261204-phase2-docling-parser
- Branch: feat/phase2-docling-parser
- Status: APPROVED (by bulandmalik, 2026-12-04) with the default answers to Q1 to Q9

## Goal
The worker parses each queued PDF with Docling in an isolated, time-limited child process into normalized `Element`s (page + `[0,1]` top-left bbox + `ContentSource`, Symbol-font units fixed, merged cells expanded, footnotes attached, page furniture dropped), stores them in `elements`, stores document metadata on `Document`, and serves them at `GET /api/documents/{id}/elements`.

## Non-goals
- Phase 2b: figure/picture/complex-table vision enrichment, `PdfiumRenderer`, `ImageDescriber` adapter, `figure_descriptions`.
- Phase 3: chunking, embedding, vector/keyword indexes (the `indexing` stage stays a no-op).
- OCR engines `vision_llm` and `azure_document_intelligence` (follow-up run, architecture 4.6).
- Moving `PdfiumInspector` out of the API (Phase 1 S2), list pagination (S8), job fencing (S9): stay deferred.
- No new contexts, aggregates or domain events; no UI.

## Open questions (default in bold; Q1, Q2 change the design, confirm at approval)
- Q1 Status after parsing: walk `parsing → indexing → ready` with indexing a no-op (as Phase 1 did), or stop at `indexing`? **Walk to `ready`**; Phase 3 re-indexes via `requeue`.
- Q2 Isolation: one child process per document (args in, JSON file out, killed at `parse_timeout_s`) or a long-lived child pool? **One child per document** (model load is seconds, parses are minutes).
- Q3 Retry: are parse timeouts and child crashes/OOM retried? **No, final `failed`** (same file, same result); other errors keep the existing `max_attempts` retry.
- Q4 `PROCUREMENT_OCR_ENGINE=vision_llm|azure_document_intelligence`: **worker refuses to start** with "OCR engine X is not available yet; use rapidocr, tesseract or off".
- Q5 Add `docling-core` (no PyTorch) to the `dev` group so the Docling→Element translation is unit-tested in `make ai-test`/CI? **Yes**, pinned to the locked version.
- Q6 Image size: switch torch to CPU-only wheels? **No, keep the current lock**; note as follow-up.
- Q7 Bake the formula model into the worker image so `FORMULA_ENRICHMENT=true` works offline? **Yes** (layout, tableformer, rapidocr, code_formula; not easyocr/picture classifier).
- Q8 Metadata as columns or one jsonb? **Five nullable text columns** (Phase 4 catalog lists title/revision).
- Q9 Elements endpoint returns `text` and is unpaginated (filter by `page`, `kind`)? **Yes**.

## Context (existing code to reuse)
- `library/domain/models.py`: `Document` lifecycle (`start_parsing`, `start_indexing(page_count)`, `mark_ready`, `mark_failed`, `requeue`), `Element`, `ElementKind` (has `PAGE_FURNITURE`), `ParsedDocument`.
- `library/application/ports.py`: `DocumentParser.parse(pdf_path)` exists; `BlobStore.path()`; `PdfInspector` (upload-time page count).
- `library/application/ingestion.py`: `ProcessNextJob._ingest` walks straight to ready; `user_message()` fixed messages; retry and give-up (S5 fixed in Phase 1).
- `shared/kernel.py` (`BBox` validates `[0,1]`, `Provenance`, `ContentSource`); `shared/kpis.py` (`INGEST_STAGE_RUNS/DURATION`, `INGEST_PAGES{ocr}`); `shared/telemetry.py` (`measured`, `bind_app_tid`).
- `bootstrap/settings.py`: `ocr_mode`, `ocr_engine`, `parse_timeout_s=1200`, `formula_enrichment`, `stale_after_s = parse_timeout_s + 300`.
- `adapters/outbound/postgres/sql.py` (`sql()`), `documents.py` (upsert), `pdfium/lock.py` (`PDFIUM_LOCK`).
- `backend/Dockerfile` worker target (Docling extra, `docling-tools models download`, `HF_HUB_OFFLINE=1`); `docker-compose.yml` worker `mem_limit: 12g`; `docling 2.155`, `rapidocr 3.10` in `uv.lock` (no `onnxruntime` locked).
- `tests/fakes.py` (`FakeParser`, conformance lines), `tests/pdfs.py` (PDFs built in code), `tests/unit/library/test_sql_comment_usage.py`.

## Design
**Port and errors** (`ports.py`): `DocumentParser.parse(pdf_path, on_progress: Callable[[int, int], None] | None = None) -> ParsedDocument`; `ParseTimeoutError`, `ParseFailedError`. New `ElementRepository`: `replace(document_id, elements)` (one transaction), `list(document_id, page: int | None, kinds: frozenset[ElementKind] | None)`. `DocumentRepository.update(document) -> bool` (UPDATE only, False if the row is gone) so a document deleted mid-parse is never re-created by a progress save. Fakes for all, with conformance lines.

**Domain** (stdlib only): `ElementKind.FOOTNOTE`; `TableData(header_rows, rows, row_notes)` on `Element.table` (cells already span-expanded; `text` stays markdown rendered from it, notes appended); `DocumentMetadata(manufacturer, part_family, document_number, revision, published)` all optional; `Document` gains `metadata` and `progress (pages_done, pages_total)`, set only via `report_progress()` (PARSING only) and `start_indexing(page_count, metadata)`. Pure functions in new `library/domain/parsing.py`:
- `remap_symbol(text)`: Adobe Symbol encoding (m→µ, W→Ω, q→θ, p→π, ...); the adapter calls it for text from fonts whose name contains `Symbol`.
- `extract_metadata(elements)`: regexes for revision (`Rev. 6`, `Rev. 20-2`), document number (`ESD5581/D`, `DS30470`), date, part family from the title; manufacturer from a small web-domain map (onsemi.com, diodes.com, sitime.com). Runs **before** furniture is dropped.
- `drop_page_furniture(elements, page_count)`: drops `PAGE_FURNITURE` plus text repeated (digits normalized) in the top/bottom 8% band on ≥50% of pages.
- `merge_continued_tables(elements)`: adjacent-page tables with the same label or "continued" caption and the same header become one element with provenance on both pages.
- `attach_footnotes(elements)`: rows referencing `(Note N)`/trailing `N` get footnote N's text in `row_notes`; footnote elements are kept.
- `keep_valid(elements, page_count)`: drops (and counts) elements with a page outside `1..page_count`.

**Ingestion** (`ProcessNextJob`, now with `parser`, `elements`, `blobs`): start_parsing → `measured(stage=parse)` call `parser.parse(blobs.path(key), on_progress=update progress)` → metadata → furniture → merge → footnotes → `keep_valid` → `elements.replace` → `start_indexing(parsed.page_count, metadata)` → `mark_ready`. Parser page count is authoritative; a mismatch with the upload-time `PdfInspector` count is logged (the inspector stays for `max_pages`/encryption rejection at upload). New fixed user messages: `PARSE_TIMEOUT` ("parsing took longer than N minutes and was stopped"), `PARSE_FAILED` ("the PDF could not be parsed"); both final per Q3. `ListElements` use case (404 for unknown document).

**Docling adapter** `library/adapters/outbound/docling/`:
- `options.py`: settings → plain `DoclingOptions` (no docling import). `ocr_mode=off` or `engine=off` → `do_ocr=False`; `auto` → `do_ocr=True, force_full_page_ocr=False, bitmap_area_threshold` (new setting `PROCUREMENT_OCR_BITMAP_AREA_THRESHOLD=0.05`; Docling then OCRs only bitmap regions above it, and pages that are essentially one bitmap); `force` → `force_full_page_ocr=True`. Engine `rapidocr` → `RapidOcrOptions`, `tesseract` → `TesseractCliOcrOptions` (apt binary, no Python binding). Table structure on (accurate), formula flag, picture images off.
- `geometry.py`: Docling bbox (points, bottom-left or top-left per `coord_origin`) → `BBox`, clamped, degenerate boxes dropped. Converted here, once.
- `translate.py` (docling-core only): `DoclingDocument` + parsed pages → `Element`s: label map (title/section_header→HEADING, text, list_item, table, picture/chart→FIGURE, caption, formula, footnote, page_header/footer→PAGE_FURNITURE), section path from heading levels, table grid (spanning cells repeated across rows), `source=OCR` when the element's cells are `from_ocr`, Symbol remap on Symbol-font cells.
- `converter.py` (needs `docling`): builds `DocumentConverter` from `DoclingOptions`, converts in 4-page `page_range` batches (progress after each), calls `translate`. Any direct pypdfium2 use in this process takes Docling's own pypdfium2 lock (Docling already serializes its calls; `PDFIUM_LOCK` is per process and not shared with the child).
- `isolated.py` `IsolatedParser` (implements the port, used by the worker): runs the child command (argv list, no shell) with `DoclingOptions` + app_tid as args, a scrubbed env (PATH, HOME, LANG, `DOCLING_ARTIFACTS_PATH`, `HF_HUB_OFFLINE`, thread limits; **no API keys**), polls a progress file, kills at `parse_timeout_s` → `ParseTimeoutError`; nonzero/signal exit → `ParseFailedError`; reads the JSON result through a strict codec (domain constructors re-validate every bbox). JSON, not pickle.
- `bootstrap/parse_child.py`: child entry point: JSON logging, binds app_tid, `RLIMIT_CORE=0`, runs `converter`, writes JSON. The API process never imports Docling.
- `bootstrap/container.py`: wires `IsolatedParser`, `PgElementRepository`, `ListElements`; rejects unsupported engines (Q4).

**Storage** `db/migrations/0002_parsing.sql` (forward-only, `IF NOT EXISTS`): documents + `manufacturer, part_family, document_number, revision, published text`; `elements(id uuid pk, document_id fk on delete cascade, ordinal int, kind text, label text, text text, source text check, section_path text[], pages int[], provenance jsonb, table_data jsonb)`, index `(document_id, ordinal)`. `stage_progress` (0001) gets `{"stage","pages_done","pages_total"}`. `PgElementRepository` uses `sql()` only, delete+insert in `conn.transaction()`, filter `%s = ANY(pages)`.

**HTTP**: `GET /api/documents/{id}/elements?page=N&kind=figure,table` → `[{id, kind, label, text, source, section_path, provenance:[{page,bbox}]}]`; `page>=1`, kinds validated (422); `DocumentOut` gains metadata and progress.

**Telemetry**: add `INGEST_ELEMENTS = ingestion.elements{kind, source}` to `shared/kpis.py` first; record `ingestion.stage.runs/duration{stage=parse}` via `measured`, `ingestion.pages{ocr}`, `ingestion.elements`, existing `jobs`. No ids or filenames in labels; child logs carry the job's app_tid.

Rejected: Docling in-process with a thread timeout (cannot kill a hung native call, OOM kills the worker); parsing in the API (attack surface, PyTorch in the API image); one adapter per OCR engine (Docling already wraps them; options suffice).

## Steps
1. Spike on the host with `uv sync --extra worker` (notes in `02-implementation.md`, no commit): confirm Docling 2.155 names for `bitmap_area_threshold`/`force_full_page_ocr`, RapidOCR/TesseractCli options, cell `font_name` + `from_ocr` access (e.g. `generate_parsed_pages`), `page_range`, picture detection of vector plots, whether `onnxruntime` must be added to the `worker` extra, Docling's pypdfium2 lock. If font names are unavailable, fallback: per-char font via pypdfium2 under that lock, matched by bbox. - verify: notes written.
2. KPI + domain types + `domain/parsing.py` - files: `shared/kpis.py`, `library/domain/models.py`, `library/domain/parsing.py` - verify: `tests/unit/library/test_parsing_rules.py`, `test_document_lifecycle.py`.
3. Ports, errors, fakes - files: `ports.py`, `tests/fakes.py` - verify: mypy, `test_fakes.py`.
4. Ingestion + `ListElements` - files: `ingestion.py`, `documents.py` - verify: `test_ingestion.py` (progress, timeout→failed message, not retried, deleted mid-parse, KPIs).
5. Migration 0002 + Postgres adapters - files: `db/migrations/0002_parsing.sql`, `postgres/elements.py`, `postgres/documents.py` - verify: integration tests, `test_sql_comment_usage.py`.
6. Docling adapter + child + wiring + settings - files: `adapters/outbound/docling/*`, `bootstrap/{parse_child,container,settings}.py`, `backend/.env.example`, `pyproject.toml` (Q5, `docling` marker) - verify: unit tests for options/geometry/translate/codec; `IsolatedParser` against a tiny scripted child (sleep→timeout, exit 1→failed, good JSON→parsed, env has no `*_KEY`).
7. HTTP route - files: `library/adapters/inbound/http.py` - verify: `test_documents_api.py`.
8. Docker/compose - `backend/Dockerfile` worker: `tesseract-ocr tesseract-ocr-eng`, explicit `docling-tools models download layout tableformer rapidocr code_formula`; api target unchanged - verify: `docker compose build worker`, image runs with network off.
9. Docling tests + docs - `tests/docling/` (`@pytest.mark.docling`, skipped by default; `make test-parser`), synthetic raster-label and scanned-page PDFs in `tests/pdfs.py`; `docs/codebase-guide.md`, `docs/verify/phase-2.md`, `backend/tests/fixtures/README.md` - verify: `make ai-test`, `make test-parser` (human, host).

## Acceptance criteria
- [ ] AC1 (BP1) `sit7101.pdf`: 16 pages, ≥10 tables, "Table 2" on pages 3 and 4 merged into one element, ≥10 figures, no element text contains the legal footer or "Rev 1.0". **Skipped: file not in repo**; the human runs it after adding it.
- [ ] AC2 (BP2) Every stored element has page in `1..page_count` and bbox in `[0,1]` with `x0<x1`, `y0<y1` (all fixtures present + synthetic PDFs; unit test for `keep_valid` and the codec).
- [ ] AC3 (BP3) AMENDED 2026-12-04 by the plan owner (Docling 2.155 has no bitmap-area threshold): `auto` maps to `do_ocr=True` with `OcrMode.PDF_AWARE_LAYOUT_REGIONS`; `force` maps to `OcrMode.FULL_PAGE`; `off` and engine `off` disable OCR (options unit test). The threshold setting is dropped. Born-digital fixture pages yield no `source=ocr` elements; OCR'd elements carry `source=ocr`.
- [ ] AC4 (BP4) A digital page with an embedded raster label drawing gets the label text (`source=ocr`).
- [ ] AC5 (BP5) A fully scanned page in `auto` mode gets text.
- [ ] AC6 (BP6) ESD5581 Rev 10 page 2 table contains `0.1 µA`, `8/20 µs`, `0.22 Ω`, `RθJA` and none of `0.1 mA`, `8/20 ms`, `0.22 W`, `RqJA` in those cells; `remap_symbol` unit-tested.
- [ ] AC7 (BP7) Revisions: ESD5581 `Rev. 6` / `Rev. 10`, PDS3200 `Rev. 20-2`, stored on `documents` and returned by `GET /api/documents/{id}`.
- [ ] AC8 (BP8) PDS3200 page 2: the 200 V value is in the VRRM, VRWM and VR rows; the RθJA rows carry notes 6, 7 and 8.
- [ ] AC9 (BP9) A parse over `parse_timeout_s` kills the child, marks the document `failed` with the fixed timeout message, job final, `ingestion.stage.runs{stage=parse,outcome=failure,error_type=ParseTimeoutError}` recorded.
- [ ] AC10 During parsing `stage_progress` reports `pages_done/pages_total`; the walk is `queued→parsing→indexing→ready`.
- [ ] AC11 `GET /api/documents/{id}/elements` filters by `page` and `kind`; unknown id 404; bad page/kind 422.
- [ ] AC12 Docling runs only in the worker's child process with no API keys in its env; the API image has no Docling; the worker image parses with network off.
- [ ] AC13 KPIs (`ingestion.stage.*`, `ingestion.pages`, `ingestion.elements`, `jobs`) asserted with `RecordingTelemetry`; child log lines carry the job's app_tid; all new SQL goes through `sql()`.
- [ ] AC14 `make ai-test` green (architecture tests, coverage ≥80%) without the `worker` extra.

## Edge cases and risks
- Empty/nil input: PDF with no text and OCR off → document `ready` with zero elements (logged), not failed; empty table cells; tables without header; zero-area Docling boxes dropped.
- Concurrency: one worker; child is the only Docling user. Deleted during parsing → `update()` returns False, child killed, job completed; element FK violation treated the same. S9 fencing still deferred (single worker; child is killed before `stale_after_s`).
- DB migration and rollback: 0002 forward-only and additive (nullable columns, new table); rollback = restore from backup; never edit 0001.
- Backwards compatibility: `DocumentOut` only gains fields; `DocumentParser` gains an optional argument; existing `ready` docs have no elements until requeued.
- AuthZ: none by design (127.0.0.1); elements are read-only and per document id.
- Docling model downloads: image bakes models and sets `HF_HUB_OFFLINE=1`; CI and the agent sandbox have no Hugging Face access, so `docling` tests are opt-in (`make test-parser`, human on host); fixture tests skip when a file is missing; AI tools never open fixture PDFs and assertions must not dump page text.
- Memory: Docling + torch peaks several GB; batching by 4 pages bounds it; a child OOM kill becomes `PARSE_FAILED`, the worker survives (12 GB `mem_limit` stays).
- Coverage 80%: `converter.py` and `parse_child.py` are not run in `make ai-test`; keep them thin and put logic in `translate.py`/domain (tested via `docling-core`, Q5).
- Heuristic fragility: furniture, continued-table, footnote and metadata rules are tuned on four datasheets; each rule unit-tested on synthetic elements, fixtures confirm.
- Symbol remap must apply only to Symbol-font text (a literal `W` in "W" units elsewhere must survive); spike risk on font-name access (step 1 fallback).
- Image size: tesseract + formula model add size; CUDA torch wheels (Q6).
- PDFium: the API keeps `PdfiumInspector` under `PDFIUM_LOCK` (S2 deferral stands); the worker parent does no PDFium work.

Plan ready for human review: .ai/runs/20261204-phase2-docling-parser/01-plan.md
