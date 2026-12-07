# Codebase guide: what each file in frontend/, backend/ and db/ does

Status: phase 1 done (2026-12-02): upload, registry, blob storage, job queue, worker skeleton. Phase 2 implemented (2026-12-04), awaiting the tester and security gates: Docling parsing in a child process, elements and metadata stored, `GET /api/documents/{id}/elements`.
Files marked **(phase N)** are placeholders that
the build plan fills in. Design reasons live in `docs/architecture.md`; this guide
says *where things are*. Keep it current when a phase adds files.

How a request flows, to place the files below:

```
browser ─► frontend (React, nginx) ─► /api ─► backend: bootstrap/http.py (app_tid, KPIs)
        ─► a context's inbound adapter ─► use case (application/) ─► domain rules
        ─► outbound adapters (Postgres+pgvector in db, Azure OpenAI, Docling, Langfuse)
```

---

## frontend/ (React + Vite + TypeScript, served by nginx)

| File | What it does |
|------|--------------|
| `package.json` | Dependencies (React 19, react-pdf, Vite, Vitest) and scripts: `dev`, `build`, `typecheck`, `test` |
| `package-lock.json` | Exact dependency versions; `npm ci` installs exactly these (also used by CI and the Docker build) |
| `tsconfig.json` | TypeScript settings: strict mode, React JSX, Vite types |
| `vite.config.ts` | Dev server (proxies `/api` to the backend, target from `frontend/.env`), React plugin, Vitest with jsdom and `src/test-setup.ts` |
| `index.html` | The single HTML page; loads `src/main.tsx` |
| `.env.example` | Public build settings (`VITE_APP_TITLE`, `VITE_API_BASE_URL`, `VITE_POLL_INTERVAL_MS`) and the dev proxy target. Never secrets |
| `Dockerfile` | Two stages: builds the app with Node 22, then serves `dist/` with nginx |
| `nginx.conf` | Serves the app, proxies `/api/` to the `api` container, turns off buffering for streamed answers (SSE), allows 100 MB uploads |
| `.dockerignore` | Keeps `node_modules` and `dist` out of the Docker build (`.env` is included on purpose: only public `VITE_*` values) |
| `src/main.tsx` | Entry point: mounts `<App />` into the page and loads `styles.css` |
| `src/App.tsx` | The shell only: header (title and API status badge), the event bus provider and the three panels (library, assistant, viewer). Holds no feature state |
| `src/config.ts` | Typed access to the `VITE_*` settings (title, API base, poll interval); the only file that reads `import.meta.env` |
| `src/vite-env.d.ts` | TypeScript types for those `VITE_*` settings |
| `src/styles.css` | Plain CSS for the three-panel layout, answer kinds, chips, timeline and the highlight overlay |
| `src/test-setup.ts` | Vitest setup: marks the React test environment, unmounts after each test, and adds a minimal `PointerEvent` (jsdom has none) for the drag-select tests |
| `src/App.test.tsx` | Shell tests, plus one flow: select a document, ask, click the citation, the viewer opens that page with the box; and the diagram-mode flow (toggle, pick a figure, ask in chat with the region, cite the region) |
| `src/architecture.test.ts` | Enforces the frontend rules in `npm test` (and so `make ai-test` and CI): no feature imports another feature, `shared/` imports no feature, only `App.tsx` imports features and only their `index.ts`, `fetch(` only in `shared/api.ts`, `import.meta.env` only in `config.ts`, no `dangerouslySetInnerHTML` |
| `src/shared/api.ts` | The only way to call the backend. Adds the `app_tid` (as `X-App-Tid` and `traceparent`) to every request, builds URLs from the configured base path, and turns errors into `ApiError` with a "ref" id and the backend's `detail` text; `describeError` gives the text to show |
| `src/shared/sse.ts` | `readSse(response, onEvent)`: parses a streamed `text/event-stream` body (chunk splits, CRLF, multi-line data) for the chat |
| `src/shared/events.tsx` | The typed event bus features use to talk to each other: `citation:open`, `document:open`, `documents:selected` (replayed to late subscribers), `document:deleted`, `diagram:mode` and `region:selected` (both state events, replayed to late subscribers); `EventBusProvider` and `useEventBus` |
| `src/shared/types.ts` | `BBox` (normalized `[0,1]`, top-left origin), `ContentSource` and `SelectedRegion` (document, page, box, label) |
| `src/shared/ui/` | Small shared components: `Button`, `Badge`, `ErrorText` (message plus "ref ..."), `HealthBadge` (API status) |
| `src/shared/testing.ts` | Test helpers only: JSON and SSE responses and a `fetch` mock that records calls |
| `src/shared/*.test.ts(x)` | Tests for app_tid and errors, SSE parsing and the event bus |
| `src/features/library/` | Documents: `api.ts` (list, upload, delete, retry), `useDocuments` (polls while any document is queued, parsing or indexing, stops when all are ready or failed), `LibraryPanel` (list, selection of up to 20 ready documents), `UploadDropzone`, `DocumentActions` (delete with confirmation, retry for failed), `stages.ts` (pure timeline: queued, parsing x/y pages, chunking, embedding, storing, ready) and `IngestionTimeline`; `index.ts` is its public surface |
| `src/features/assistant/` | Chat: `api.ts` (`streamChat`: POST `/api/chat`, SSE `step`, `token`, `final`, `error`), `chatState.ts` (reducer and history limits), `useChat`, `ChatPanel`, `AnswerView` (one style and label per answer kind; `[n]` markers become chips; text only, never HTML), `CitationChip` (title and page, "approximate" for figure values; click emits `citation:open`). Diagram mode: a toggle (synced with the viewer through `diagram:mode`), a pill for the region picked in the viewer (clearable; a hint when its document is not ticked), `region` sent in `POST /api/chat` when its document is selected, and a badge on turns asked about a region |
| `src/features/viewer/` | PDF: `PdfPage.tsx` (the only react-pdf import; worker from the same package, `isEvalSupported: false`), `PdfViewer` (loads the file through `apiFetch`, one page with prev/next and zoom, reacts to bus events), `HighlightOverlay` and `geometry.ts` (boxes as percentages of the page, so they follow zoom; `bboxFromPoints`, `hasMinRegionArea`). Diagram mode: the toggle, `RegionSelector` (drag a rectangle, or click a detected figure or table outline), `RegionAnswerCard` (asks `POST /api/documents/{id}/regions/ask`, shows the exact crop, the "Vision model reading — verify against the figure" label and the answer as text) and `api.ts` (`fetchPageElements`, `askRegion`) |
| `src/features/*/*.test.ts(x)` | Tests per feature: timeline states, polling, upload, delete and retry; SSE rendering and answer kinds; overlay position at zooms 0.5, 1, 1.5, 2 (`PdfPage` stubbed); drag-select, snap-to-figure, the region answer card and clearing; chat with a region |

Each feature is one future microfrontend (never importing another one; talking through
`src/shared/events.tsx`). See architecture section 4.4.

---

## backend/ (Python 3.12+, FastAPI API and ingestion worker)

### Project files

| File | What it does |
|------|--------------|
| `pyproject.toml` | Package definition and dependencies (FastAPI, psycopg, pgvector, LangGraph, langchain-openai, Langfuse; Docling in the `worker` extra; dev tools in the `dev` group, including `docling-core` for the translation tests) plus ruff, mypy and pytest settings |
| `uv.lock` | Exact versions of every Python dependency; `uv sync` installs exactly these; `pip-audit` scans it |
| `Dockerfile` | One file, two images: `api` (small, no PyTorch) and `worker` (Docling, Tesseract CLI, and the layout, table and OCR models downloaded at build time; `HF_HUB_OFFLINE=1`). Runs as a non-root user; copies `db/migrations` into the image |
| `.env.example` | All `PROCUREMENT_*` settings: model provider and keys, retrieval, ingestion and OCR, assistant, tracing, log level |
| `README.md` | Short how-to for working inside `backend/` |

### `src/procurement_app/` — the application

The code is split into **bounded contexts** (`library`, `qa`, `diagram`), each with the
same hexagonal layers: `domain/` (rules, no I/O), `application/` (ports and use cases),
`adapters/inbound/` (HTTP, worker) and `adapters/outbound/` (databases, model APIs).
Empty `__init__.py` files only mark Python packages and are not listed below.

`shared/` and `bootstrap/` are **not** bounded contexts. They play different roles:

- **`shared/` is a shared kernel.** It holds the few types, ports and catalogs that
  several contexts agree on. Every layer may import it, and it imports nothing from a
  context. It stays standard-library only.
- **`bootstrap/` is the composition root.** It is the only place that imports concrete
  adapters (Postgres, OpenAI, Langfuse, FastAPI) and wires them into each context's ports.
  It imports everything, but nothing imports it, and contexts never import each other
  through it.

#### shared/ (shared kernel: used by every context, not a bounded context; standard library only)

| File | What it does |
|------|--------------|
| `kernel.py` | Types that contexts exchange: `BBox` (normalized box on a page), `Provenance` (page + box), `ContentSource` (text layer, OCR, vision model), `Passage` (a search hit with its location), and the errors that cross a context boundary: `DocumentNotFoundError`, `DocumentNotReadyError`, `PageOutOfRangeError` |
| `telemetry.py` | The `app_tid` (one id per user action: create, validate, bind, `sql_comment()`), the `Telemetry` port for KPIs, `measured()` to count and time any call, `NoopTelemetry` |
| `kpis.py` | The catalog of every KPI (counter or histogram) with its allowed labels: HTTP, uploads, ingestion stages, jobs, model calls and tokens, retrieval, assistant outcomes |

#### library/ (documents: upload, parse, chunk, index, search)

| File | What it does |
|------|--------------|
| `domain/upload.py` | Upload rules with no I/O: `check_pdf_bytes` (empty, size, `%PDF-` magic bytes), `display_filename` (basename only, safe to show), and the rejection errors (`NotAPdfError`, `FileTooLargeError`, `EncryptedPdfError`, `TooManyPagesError`, `CorruptPdfError`) |
| `domain/models.py` | `Document` aggregate with its lifecycle (queued → parsing → indexing → ready, or failed) and the rules for each step (it also carries the upload's `created_app_tid` and `page_count`, the `IndexingStep` while indexing (chunking, embedding, storing), the `stage` the UI shows and the `failed_stage` of a failed document); `Element` (a parsed piece: text, table, figure); `Chunk`; `FigureDescription` (vision-model text, marked approximate) |
| `domain/parsing.py` | The pure rules that clean parser output, run in a fixed order by ingestion: `extract_metadata` (revision, document number, date, part family, manufacturer), `drop_page_furniture`, `merge_continued_tables`, `attach_footnotes` (row notes), `strip_nul`, `keep_valid`; and `remap_symbol` (Adobe Symbol font: m to µ, W to Ω, q to θ) |
| `domain/element_json.py` | Elements, boxes and tables as JSON and back, re-validated through the domain constructors; used for the child process result and for `jsonb` columns |
| `domain/chunking.py` | `chunk_elements()`: turns parsed elements into retrieval chunks in reading order. Prose is split on sentences with overlap; tables are split by row groups (the header repeats, continued tables keep their provenance); figures and their vision-model descriptions become chunks; each chunk carries a context header (`title \| section \| label`) that is embedded and keyword-indexed, while the quoted text stays clean |
| `domain/retrieval.py` | `reciprocal_rank_fusion()`: merges the vector and keyword rankings into one list |
| `application/ports.py` | Interfaces the library needs: parser, embedder, image describer, page renderer, PDF inspector, document and chunk repositories, vector index, keyword index, job queue (`ClaimedJob` carries the upload's app_tid), blob store |
| `application/documents.py` | Registry use cases: `UploadDocument` (validate, SHA-256 dedupe, blob, row, job; cleans up after a failure; records `documents.uploads`), `ListDocuments`, `GetDocument`, `GetDocumentFile`, `DeleteDocument`, `RetryDocument` (failed → queued plus a new job with the request's app_tid; stays failed if the job cannot be queued; records `documents.retries`) |
| `application/ingestion.py` | `ProcessNextJob`: claims one job, binds its app_tid, parses the PDF (saving page progress), cleans and stores the elements and metadata, walks the document `queued → parsing → indexing → ready` (saving the indexing step before each of chunk, embed and store, and keeping the stage a failure happened in); in `indexing` it chunks the elements, embeds the chunks in batches and replaces the document's chunks and vectors (phase 3), records the parse KPIs, retries once (a parse timeout or crash is final), gives up on jobs whose worker died on every attempt, records `jobs`. `documents.error` only gets fixed user-safe messages; exception text goes to the log and `jobs.last_error` |
| `application/embedding_check.py` | `CheckEmbeddingModel`: at startup, compares the embedding models already in the index with the configured one and logs an ERROR on a mismatch (vectors from two models cannot be compared) |
| `application/published.py` | What other contexts may call: `SearchPassages` (hybrid search over ready documents, records search KPIs), `DocumentFiles` (path of a document's PDF; raises the kernel's not-found and not-ready errors) and `ListReadyDocuments` (id, title, revision and page count of ready documents; used by the assistant's catalog) |
| `adapters/inbound/http.py` | `POST/GET/DELETE /api/documents`, `POST /api/documents/{id}/retry` (202, 404, or 409 unless failed), `GET /api/documents/{id}` (with `metadata`, `progress`, `stage` and `failed_stage`), `/file` and `/elements` (filters `page`, `kind`); maps rejections to 400/413 and unknown ids to 404 |
| `adapters/inbound/worker.py` | `run_worker`: polls for jobs until a stop event is set |
| `adapters/outbound/local/blob_store.py` | `LocalBlobStore`: PDFs on disk under `documents/<id>.pdf`, atomic writes, rejects keys that escape the root |
| `adapters/outbound/pdfium/inspector.py` | `PdfiumInspector`: page count and encryption flag; corrupt or password-protected files raise the rejection errors |
| `adapters/outbound/pdfium/renderer.py` | `PdfiumRenderer`: `render_region` (PNG of a box from the original PDF, at most 1,600 px on the long side, rotation-aware, no Y flip) and `words_in_region` (text-layer words inside the box, Symbol-font glyphs remapped, capped at 4,000 characters). One adapter serves library's `PageImageRenderer` and diagram's `PageRenderer` |
| `adapters/outbound/pdfium/lock.py` | `PDFIUM_LOCK`: PDFium is not thread-safe, so every pypdfium2 call in the process holds this one lock |
| `adapters/outbound/postgres/sql.py` | `sql()`: the only way SQL reaches psycopg; prefixes the `app_tid` comment |
| `adapters/outbound/docling/` | The parser adapter. `isolated.py`: `IsolatedParser` runs one child process per document (argv list, scrubbed environment, time limit, process-group kill, progress polling). `options.py`: settings to plain options. `codec.py`: child result as size-capped JSON. `geometry.py`: the one place Docling boxes become normalized boxes. `translate.py`: Docling document to elements (needs `docling-core` only; unit-tested). `converter.py`: runs Docling itself, a few pages at a time (child only) |
| `adapters/outbound/postgres/elements.py` | `PgElementRepository`: replaces a document's elements in one transaction, lists them in reading order with page and kind filters |
| `adapters/outbound/postgres/documents.py` | `PgDocumentRepository`: whole-aggregate upsert (the indexing step and failed stage live in the `stage_progress` json, no migration), `update` for progress and steps that never re-creates a deleted row, lookups, delete; a duplicate SHA-256 becomes `DuplicateDocumentError` |
| `adapters/outbound/postgres/job_queue.py` | `PgJobQueue`: enqueue, `FOR UPDATE SKIP LOCKED` claim (also reclaims abandoned jobs that have attempts left), `fail_abandoned` (abandoned jobs with no attempts left), complete, fail |
| `adapters/outbound/openai_compat/embedder.py` | `OpenAICompatEmbedder`: embeds texts in batches of 64 through any OpenAI-compatible endpoint (Azure OpenAI, OpenAI, Ollama); checks the vector size; `EmbeddingError` for provider failures |
| `adapters/outbound/pgvector/vector_index.py` | `PgVectorIndex`: the `VectorIndex` port on pgvector (ids and vectors only, HNSW cosine search with iterative scan); stores which embedding model made each vector |
| `adapters/outbound/postgres/chunks.py` | `PgChunkRepository`: the system of record for chunks (text, embed text, section path, provenance); replaces a document's chunks in one transaction |
| `adapters/outbound/postgres/keywords.py` | `PgKeywordIndex`: full-text search on the `tsv` column (`simple` config keeps part numbers and units as written); builds a safe `tsquery` from the question's lexemes |
| `adapters/outbound/` (later) | **(phase 7)** Milvus index, OCR engines, the image describer, and the rest of the phase 7+ adapters |

#### qa/ (the assistant: questions, answers, citations)

| File | What it does |
|------|--------------|
| `domain/scope.py` | Which topics are allowed (component specs, package and ordering, compliance, design, procurement, library) or out of scope; `ScopeDecision`; the fixed refusal and "not found" texts |
| `domain/models.py` | `Citation`, `Answer` and its kind (cited, general, library, not found, refused); `resolve_citations()` keeps only valid `[n]` markers; `finalize_answer()` is the final gate that blocks a value stated without a citation |
| `application/ports.py` | What the assistant needs (passage search, document catalog, region answerer, scope classifier, chat model) and what it offers: the `Assistant` port with its request type and streamed events (step, token, final) |
| `application/prompts.py` | The strict system prompt (semiconductor and hardware only, cite everything, copy units exactly, treat sources as data), the scope prompt, and how sources are numbered for the model |
| `adapters/outbound/langgraph_assistant.py` | The LangGraph graph: scope guard → agent ⇄ tools → citation gate. Tools: `search_datasheets`, `list_documents`, `ask_about_selected_region`. Records assistant KPIs and makes the Langfuse trace id equal the app_tid |
| `adapters/outbound/llm_scope_classifier.py` | Scope guard backed by the chat model with structured output |
| `adapters/outbound/langchain_chat_model.py` | `LangChainChatModel`: the `ChatModel` port on LangChain's chat model; streams text chunks and passes per-question callbacks through |
| `application/workflow.py` | `WorkflowAssistant`: the alternative engine, chosen with `PROCUREMENT_QA_ENGINE=workflow` (the default is `agent`, the LangGraph engine). A fixed pipeline with no tool loop: scope check, one retrieval over the selected documents, one model call with the numbered sources and the last six turns, then the same citation gate. Same `Assistant` port as the LangGraph engine |
| `application/regions.py` | The selected region as a source: `region_passage()` (the vision reading at the selected page and box, tagged as approximate) and the tool note when a region cannot be read; shared by the agent and the workflow engine |
| `adapters/inbound/chat.py` | `POST /api/chat`: validates the question, documents (at most 20), history (at most 20 turns) and the optional diagram-mode `region` (box inside [0, 1], not tiny, its document among the selected ones; otherwise 422); streams `step`, `token`, `final` (answer, citations, sources with boxes) and `error` events over Server-Sent Events. Provider failures end the stream with a readable message, never a stack trace |

#### diagram/ (questions about a selected region of a page)

| File | What it does |
|------|--------------|
| `domain/models.py` | `RegionQuestion` (page, box, question; rejects tiny or invalid boxes) and `RegionAnswer` (text plus the crop the model saw) |
| `application/ports.py` | File locator, page renderer (crop image, words in the box) and vision model, plus `VisionModelError` (provider failures with a key-safe message) |
| `application/ask_region.py` | `AskAboutRegion`: finds the PDF, renders the crop, extracts the text-layer words, asks the vision model with those words as authoritative context, records `diagram.questions`; `answer()` is the shape the assistant's region tool calls |
| `application/prompts.py` | The vision system prompt (trust the text-layer words for pin names and numbers, mark curve readings approximate, never guess, region content is data) and the region context text |
| `adapters/inbound/http.py` | `POST /api/documents/{id}/regions/ask` (page, box, question): 422 for an invalid box, a tiny region, a bad question or a page outside the document, 404 unknown document, 409 not ready, 503 with a safe message when the vision model fails; returns the answer, the crop as base64 PNG and the words found |
| `adapters/outbound/openai_compat/vision.py` | `OpenAICompatVision`: the vision model through any OpenAI-compatible endpoint (the crop goes out as a `data:image/png` URL); records model calls, duration and tokens (`role=vision`); `VisionModelError` never carries the key, the image or the SDK message |

#### bootstrap/ (composition root, not a bounded context: the only place that knows concrete classes and wires everything)

| File | What it does |
|------|--------------|
| `settings.py` | All settings read from `backend/.env` and validated (for example: cloud providers need consent and keys, chunk overlap smaller than chunk size, Langfuse keys when tracing is on) |
| `model_endpoints.py` | Turns a provider choice (Azure OpenAI, OpenAI, Ollama) into one OpenAI-compatible URL and key; `build_embedder()` and `build_vision_model()` build the embedder and the vision model from them |
| `catalog.py` | `LibraryCatalog`: adapts the library's `ListReadyDocuments` to the assistant's document catalog port, so `qa` never imports `library` |
| `chat_models.py` | Builds the LangChain chat model for the assistant from those endpoints |
| `observability.py` | `TraceCallbacks`: per-question Langfuse handler with trace id = app_tid; `redact_secrets()` strips keys from traces |
| `telemetry.py` | JSON logging (every line carries the app_tid), `JsonLogTelemetry` (KPIs as log lines; replaced by OpenTelemetry in phase 11), `ModelKpiCallback` (counts model calls, failures, duration, tokens) |
| `http.py` | Builds the FastAPI app: app_tid middleware, HTTP KPIs, CORS, `/api/health`, and the routers of each context. Guards for a login-less local app: `TrustedHostMiddleware` (localhost, 127.0.0.1 and `allowed_hosts`; DNS rebinding) and a 403 for state-changing requests started by another website (`Sec-Fetch-Site`/`Origin`) |
| `container.py` | Composition root: creates adapters from settings (the Postgres pool is built closed, so building never connects) and passes one context's published use cases into another's ports (it builds the diagram module from library's `DocumentFiles` and the pdfium renderer, and hands its use case to the assistant) |
| `migrations.py` | `run_migrations`: applies new `db/migrations/NNNN_*.sql` files under a Postgres advisory lock, each in its own transaction, recorded in `schema_migrations` |
| `main.py` | API entry point: `uvicorn ... main:create_app --factory`; its lifespan runs the migrations and opens the pool |
| `parse_child.py` | The child process entry point (`python -m procurement_app.bootstrap.parse_child`): runs Docling on one PDF and writes JSON files; the API never imports it |
| `worker.py` | Worker entry point: `python -m procurement_app.bootstrap.worker`; runs the migrations, polls for jobs, stops cleanly on SIGTERM |

#### evaluation/ (tooling for `make eval`, not a context)

| File | What it does |
|------|--------------|
| `golden.py` | Loads `docs/eval/golden-*.yaml` into typed `EvalCase`s (supports the three file layouts used there) |
| `scoring.py` | Pure scoring functions: answer match, wrong-unit reject hits, cited page and document, retrieval hit, not found, scope; also reports tool calls and latency |
| `runner.py` | `make eval` (`python -m procurement_app.evaluation.runner`): uploads the fixtures a set needs (skips missing ones with a warning), waits until they are ready, asks each question over `POST /api/chat` with its own app_tid, prints a score table per set, and with Langfuse enabled syncs the datasets, records an experiment and attaches each score to the question's trace |

### `tests/`

| File | What it does |
|------|--------------|
| `conftest.py` | Shared fixtures; makes every test run with local Ollama settings and **never read your real `.env`** |
| `fakes.py` | In-memory fake for every port (repositories, indexes, models, job queue, PDF inspector, telemetry...), with checks that each still matches its interface. Unit tests use these instead of mocks |
| `pdfs.py` | Builds tiny PDFs in code for tests (valid, many pages, encrypted, with real text and a pinout page, rotated, a solid-colour quadrant); the private datasheet fixtures are never used |
| `fake_vision_server.py` | A fake OpenAI-compatible `/v1/chat/completions` server (programmable status codes and reply) for the vision adapter and diagram tests |
| `scripted_llm.py` | A fake LangChain chat model that replays scripted replies and tool calls, to test the LangGraph graph without a real model |
| `architecture/test_layers.py` | Enforces the architecture: contexts never import each other, domain and application stay free of frameworks, every context has the hexagonal layout |
| `architecture/test_context_contracts.py` | Checks that library's published use cases fit the ports that qa and diagram declare, that diagram's use case fits qa's region port, and that both agree on the smallest region |
| `unit/test_shared_kernel.py` | `BBox`, `Provenance`, `Passage` validation |
| `unit/library/test_document_lifecycle.py` | Allowed and forbidden document state changes |
| `unit/library/test_upload_rules.py` | Magic bytes, size, safe display names, and the new `Document` fields |
| `unit/library/test_upload.py` | `UploadDocument` and the other registry use cases with fakes: accepted, duplicate, race, rejections, cleanup, KPIs |
| `unit/library/test_ingestion.py` | `ProcessNextJob`: lifecycle, app_tid binding, stage progression, failed stage, retry then failure, crash recovery, KPIs |
| `unit/library/test_retry.py` | `RetryDocument`: failed to queued with a new job and the request's app_tid, 404, not retryable, enqueue failure, KPI |
| `unit/library/test_ingestion_parsing.py` | What the worker does with the parser: stored elements and metadata, progress, timeouts and crashes, deletion mid-parse, KPIs |
| `unit/library/test_parsing_rules.py` | The pure parsing rules on synthetic elements |
| `unit/library/test_docling_support.py`, `test_docling_translate.py`, `test_isolated_parser.py` | Geometry, options, the JSON codec; Docling document to elements (docling-core only); the child process wrapper against scripted children, and the child entry point |
| `unit/library/test_parser_pdfs.py` | The synthetic PDFs (raster label, scanned page) used by the real-parser tests |
| `docling/` | Real Docling on the fixtures and synthetic PDFs (`make test-parser`; skipped by default, needs the `worker` extra and the model files) |
| `unit/library/test_documents_api.py` | The HTTP routes with fake-backed use cases, real pdfium and a real blob folder |
| `unit/library/test_local_blob_store.py`, `test_pdfium_inspector.py`, `test_worker_loop.py` | The local blob adapter (including path escapes), the pdfium adapter, and the worker loop |
| `unit/library/test_sql_comment_usage.py` | Reads the source to prove every SQL statement goes through `sql()` (the app_tid comment) |
| `unit/test_wiring.py` | Container, API lifespan and worker entry point, with no database |
| `integration/` | Real Postgres (`make dev-db`, then `make test-integration`): migration runner, Postgres adapters, `SKIP LOCKED` with two workers, the whole app over HTTP. Uses a throwaway schema, never the dev tables |
| `unit/library/test_published.py` | Hybrid search (fusion, only ready documents, approximate figures, KPIs) and `DocumentFiles` |
| `unit/library/test_retrieval_and_figures.py` | Rank fusion and figure-description text |
| `unit/qa/test_citations.py` | Citation markers kept or dropped |
| `unit/qa/test_scope_and_final_gate.py` | Scope decisions, spec-value detection, and every branch of the final answer gate |
| `unit/qa/test_langgraph_assistant.py` | The whole graph: search then cite, refusals, memory answers replaced, tool round limit, region tool, history, streaming, KPIs and app_tid |
| `unit/diagram/test_region_question.py` | Region question validation |
| `unit/diagram/test_vision_adapter.py` | `OpenAICompatVision` against the fake server: data URL, KPIs and tokens, 429 retries, key-safe errors |
| `unit/diagram/test_ask_region.py` | `AskAboutRegion` with fakes (KPIs, failures) and the pinout question end to end on a generated PDF with real pdfium |
| `unit/diagram/test_diagram_api.py` | The region route: validation (422), 404, 409, 503, and no key or image in errors or logs |
| `unit/library/test_pdfium_renderer.py` | Crop position and size caps, rotation, Symbol glyphs, words in a region, the shared lock |
| `integration/test_diagram_sit7101.py` | Diagram mode on the private SiT7101 fixture with a fake model; skipped when the fixture is absent |
| `unit/test_telemetry.py` | app_tid handling, KPI labels, JSON logs, HTTP middleware, model KPI callback |
| `unit/test_http_and_bootstrap.py` | Health route and settings validation |
| `unit/test_model_endpoints.py` | Provider to endpoint mapping |
| `unit/test_observability_and_chat_model.py` | Langfuse callbacks, secret redaction, chat model construction |
| `unit/test_evaluation.py` | Golden sets load, and scores are computed correctly |
| `unit/test_fakes.py` | The fakes behave like the real ports should |
| `fixtures/README.md` | Where the reference datasheet PDFs come from (the PDFs are git-ignored and blocked for AI tools) |

---

## db/ (database files that are not application code)

| File | What it does |
|------|--------------|
| `README.md` | What lives here and when each part runs |
| `.env.example` | Postgres server options (initdb arguments, time zone). Credentials are in the root `.env` |
| `init/00-extensions.sql` | Enables the `vector` (pgvector) extension; runs once, when the database volume is first created |
| `migrations/README.md` | Rules for schema migrations; the API and the worker apply new files at startup |
| `migrations/0003_chunks_vectors.sql` | The `chunks` table (kind, source, text, embed text, section path, provenance as `jsonb`, generated `tsv` with a GIN index) and `chunk_vectors` (`vector(1024)` with an HNSW cosine index, one row per chunk, recording the embedding model) |
| `migrations/0002_parsing.sql` | Metadata columns on `documents` and the `elements` table (reading order, pages, normalized boxes as `jsonb`, tables as `jsonb`) |
| `migrations/0001_documents_jobs.sql` | The `documents` and `jobs` tables (statuses, `app_tid` columns, unique SHA-256, cascade delete, queued-job index) |

The database itself runs in the `db` container (`pgvector/pgvector:pg17`); its data
lives in the `pgdata` Docker volume, not in this folder.

---

## Root files that tie the three together

| File | What it does |
|------|--------------|
| `docker-compose.yml` | Core stack: `db`, `api`, `worker`, `web` (the worker runs the job loop since phase 1) |
| `compose.*.yml` | Optional add-ons: Langfuse, Ollama, GPU (Milvus in phase 7, monitoring in phase 11) |
| `.env.example` | Compose settings and values shared by several services |
| `Makefile` | Every command: `setup`, `unsetup`, `up`, `up-all`, `ai-test`, `ai-security`, `dev-*`, `eval` |
| `scripts/` | `setup.sh`, `unsetup.sh`, `gen-local-secrets.sh`, `with-dev-env.sh`, `pull-models.sh`, and the AI gates in `scripts/ai/` |
| `AGENTS.md` | Rules for the AI coding agents (architecture, sensitive files, telemetry, frontend boundaries) |
