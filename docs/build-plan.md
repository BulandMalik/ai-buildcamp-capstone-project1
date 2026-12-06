# Build plan

Each phase is one `/ship-feature` run: planner, then your approval, then implementer,
tester, security and a draft PR. Phases are ordered so that the app is usable end to
end as early as possible (phase 5), and quality work comes after there is an eval to
measure it with.

Before starting a phase, paste its **Command** line into Cursor agent chat. The
planner reads `AGENTS.md`, `docs/architecture.md` and this file. Approve the plan
only if it matches the acceptance criteria below; edit `01-plan.md` if not.

Rules that apply to every phase:
- Code goes in the owning bounded context (`library`, `qa`, `diagram`); see
  architecture section 3. New external systems go behind a port in
  `<context>/application/ports.py`, with an adapter in `<context>/adapters/outbound/`
  and an in-memory fake in `backend/tests/fakes.py`. Contexts never import each other.
- Unit tests use fakes. Tests that need Postgres or Ollama are marked
  `@pytest.mark.integration` and run with `make test-integration` (stack up).
- `make ai-test` must stay green, including the architecture test.
- **Telemetry in every phase** (architecture section 11): every use case and outbound
  adapter records its KPIs from `shared/kpis.py` through the injected `Telemetry`
  port (use `measured(...)` for calls: count, outcome, error type, duration). Add a
  KPI to the catalog before using it. Tests assert KPIs with `RecordingTelemetry`.
- **app_tid in every phase**: inbound adapters bind it (HTTP middleware already does;
  the worker binds the job's `app_tid`), SQL starts with `sql_comment()`, logs go
  through `logging` (the JSON formatter adds it). Never use it as a metric label.

---

## Phase 0: Scaffold (done in this zip)

Repo layout, kit merged, `AGENTS.md` project section, three bounded contexts
(library, qa, diagram) with domain models and ports, `Document` lifecycle aggregate,
citation resolution, hybrid `SearchPassages` (vector + keyword + RRF) over swappable
ports, figure-description model, provider settings (Azure OpenAI default, OpenAI,
Ollama), settings, FastAPI app with `/api/health`, composition root,
architecture tests (layers and context isolation),
Dockerfiles, `docker-compose.yml`, frontend skeleton, CI.
Assistant skeleton: `Assistant` port and events, scope policy (`Topic`,
`ScopeDecision`), strict system and scope prompts, `finalize_answer()` citation gate,
the LangGraph graph (`LangGraphAssistant`) and `LlmScopeClassifier`, tested with a
scripted chat model; Langfuse add-on `compose.observability.yml`, `make secrets`,
`make up-all`, Langfuse callback wiring in `bootstrap/observability.py`; eval loader
and scoring functions with `golden-scope.yaml`.
Telemetry: `Telemetry` port, `measured()`, KPI catalog (`shared/kpis.py`), app_tid
context and validation, JSON logging, `JsonLogTelemetry`, HTTP middleware (app_tid in
and out, HTTP KPIs), `ModelKpiCallback`, KPIs in `SearchPassages` and the assistant,
web client `apiFetch` sending `X-App-Tid` + `traceparent`.

**You do:** unzip, `git init`, commit on `main`, then follow the README quick start.

## Phase 1: Document upload and registry

**Command:**
`/ship-feature Phase 1 from docs/build-plan.md: PDF upload, document registry, blob storage, Postgres job queue and worker skeleton`

Scope (library context): SQL migrations runner (reads `db/migrations/`, path from settings; `/app/db/migrations` in the image) + `db/migrations/0001_documents_jobs.sql`; `LocalBlobStore`,
`PgDocumentRepository`, `PgJobQueue` adapters; `UploadDocument`, `ListDocuments`,
`GetDocument`, `DeleteDocument` use cases; routes `POST/GET/DELETE /api/documents`,
`GET /api/documents/{id}/file`; worker process that claims jobs and (for now) walks
the `Document` lifecycle straight to `ready`; remove the `pipeline` profile from the worker in `docker-compose.yml` (and the `--profile pipeline` flag from `make up-all`).

Acceptance criteria:
- Uploading a valid PDF returns 202 and an id; the row has `status=queued`, then the
  worker moves it to `ready`.
- Non-PDF (bad magic bytes), over-size, and encrypted files return 400/413 with a
  clear message, and nothing is stored.
- Uploading the same file twice returns the same id (SHA-256 dedupe).
- Deleting removes the row, jobs and blob; deleting an unknown id returns 404.
- Two workers never claim the same job (`SKIP LOCKED`), proven by an integration test.
- The upload's `app_tid` is stored on the `jobs` row (and `documents.created_app_tid`);
  the worker binds it while processing, so every log line of that ingestion carries
  it; every SQL statement starts with `sql_comment()`.
- KPIs recorded: `documents.uploads` (accepted, duplicate, rejected) and `jobs`
  (success, failure, retried), asserted with `RecordingTelemetry`.

## Phase 2: Parsing with Docling (+ OCR engines)

**Command:**
`/ship-feature Phase 2 from docs/build-plan.md: Docling parser adapter producing normalized elements with page and bbox provenance, with configurable OCR engine`

Scope (library context): `DoclingParser` adapter (OCR mode auto/off/force, table
structure on, formula enrichment flag); OCR engine from `PROCUREMENT_OCR_ENGINE`
(`rapidocr` default, `tesseract`, `off`; `vision_llm` and
`azure_document_intelligence` may come as a follow-up run, see architecture 4.6);
every element carries its `ContentSource`; **Symbol-font glyph remapping** (µ, Ω, θ;
architecture section 2); document metadata (manufacturer, part family, document
number, revision, date) stored on `Document`; merged table cells expanded and
footnotes attached to their table; coordinate normalization to top-left
`[0,1]`; page-furniture filter (domain function); `elements` table; worker stage
`parsing` with progress; `GET /api/documents/{id}/elements`.

Acceptance criteria:
- On `backend/tests/fixtures/sit7101.pdf` (you add it; it is not redistributable in the
  repo by default, so the test is skipped when absent): 16 pages; at least 10 tables
  detected; "Table 2" found on pages 3 and 4 and merged into one table; at least 10
  figures detected; no element text contains the legal footer or "Rev 1.0".
- Every element has a page in `1..page_count` and a bbox inside `[0,1]` with
  `x0<x1`, `y0<y1`.
- In `auto` mode OCR runs only on layout regions that overlap a bitmap or hold no
  text-layer text (Docling `OcrMode.PDF_AWARE_LAYOUT_REGIONS`; assert via a parser-options
  test); `force` maps to `OcrMode.FULL_PAGE`, `off` or engine `off` disables OCR. Text,
  tables and vector figures are not OCR'd, and OCR'd elements have `source=ocr`.
  (Decision: Docling 2.155 has no bitmap-area threshold; see the Phase 2 run notes.)
- A digital page with an embedded raster drawing gets text for the drawing's labels.
- A fully scanned page in `auto` mode gets text for that page.
- ESD5581 Rev 10 page 2: the parsed table says `0.1 µA`, `8/20 µs`, `0.22 Ω`, `RθJA`
  (never `mA`, `ms`, `W`, `RqJA` for those cells).
- ESD5581 documents get revision `Rev. 6` / `Rev. 10`; PDS3200 gets `Rev. 20-2`.
- PDS3200 page 2: the 200 V cell is attached to VRRM, VRWM and VR rows; the RθJA rows
  carry the text of notes 6, 7 and 8.
- Parse timeout marks the document `failed` with a readable error.

## Phase 2b: Figure, picture and complex-table enrichment

**Command:**
`/ship-feature Phase 2b from docs/build-plan.md: vision-model enrichment of figures, pictures and complex tables at ingestion, cached by image hash`

Scope (library context): `PdfiumRenderer` adapter (`PageImageRenderer`; bootstrap also
passes it to Diagram later); `OpenAICompatImageDescriber` adapter for the
`ImageDescriber` port (Azure OpenAI by default; prompt asks for JSON with `summary`,
`transcribed_text`, `data_markdown`; the text-layer words inside the region are passed
in as authoritative); complex-table check (architecture 4.6); `figure_descriptions`
cache table; bounded concurrency (4) and 429 backoff; `PROCUREMENT_FIGURE_ENRICHMENT`
flag.

Acceptance criteria:
- On the SiT7101: the pinout figure (page 1) yields a description containing "CLK"
  and "6"; the phase-noise plot (page 10) yields a description that mentions phase
  noise and dBc/Hz, stored with `source=vision_model`.
- ESD5581 page 5: the IEC 61000-4-2 table inside Figure 10 is captured (level 4:
  8 kV, 30 A first peak); PDS3200 page 4: package dimension A max 1.15 is captured.
- Re-indexing the same document makes zero new vision calls (cache hit by image hash).
- A vision call that fails or returns invalid JSON skips that figure, logs a warning,
  and the document still becomes `ready`.
- With `FIGURE_ENRICHMENT=false`, no vision calls are made.
- Unit tests use `FakeImageDescriber`; one integration test hits the configured
  provider.

## Phase 3: Chunking, embedding, indexing

**Command:**
`/ship-feature Phase 3 from docs/build-plan.md: structure-aware chunker with context header and overlap, OpenAI-compatible embedder, pgvector VectorIndex and Postgres keyword index`

Scope (library context): domain `chunk_elements()` per architecture section 5.3
(structure-aware, not page-per-chunk; context header; prose overlap of
`CHUNK_OVERLAP_CHARS`; table header and group-row repetition; continued-table merge;
figure-description chunks); `OpenAICompatEmbedder` on the `openai` SDK (batches of
64, timeout, retries with backoff, `dimensions=1024` for text-embedding-3 models),
client built in `bootstrap` from `resolve_endpoint()`; `PgChunkRepository`,
`PgVectorIndex` (`chunk_vectors` table, HNSW) and `PgKeywordIndex` (tsvector);
**a shared `VectorIndex` contract test** (architecture 4.2) that every vector adapter
must pass; stored `embedding_model` with startup mismatch check.

Acceptance criteria:
- Chunks are not page-sized: Table 2 (pages 3 and 4) produces several row-group
  chunks, and each contains the header row `Parameters | Symbol | Min. | Typ. | Max. |
  Unit | Condition` and its group row (e.g. "Holdover").
- A table chunk that spans the page break has provenance on both pages.
- Every chunk's `embed_text` starts with `document title | section path | label`.
- Consecutive prose chunks in the same section overlap by at most
  `CHUNK_OVERLAP_CHARS`, cut at a sentence boundary; table chunks never overlap rows;
  no chunk crosses a section boundary.
- No chunk exceeds `CHUNK_MAX_CHARS` except a single oversized table row (logged).
- `PgVectorIndex` passes the shared contract test.
- Re-indexing is idempotent and the document is searchable only after chunks,
  vectors and keywords are all written.
- The embedder works against a fake OpenAI-compatible HTTP server in tests; API keys
  never appear in logs or exception messages.

## Phase 4: LangGraph assistant with cited answers + Langfuse evals

**Command:**
`/ship-feature Phase 4 from docs/build-plan.md: wire the LangGraph assistant to real retrieval, POST /api/chat over SSE, the workflow baseline, and make eval with Langfuse experiments`

Already in the scaffold (keep, do not rewrite): `LangGraphAssistant` (scope guard,
agent, tools, finalize), `LlmScopeClassifier`, prompts, `finalize_answer()`,
`build_chat_model()`, `TraceCallbacks`, `ModelKpiCallback`, eval loader and scoring.

Scope: library `ListDocuments` published use case (title, revision, page count),
wired to qa's `DocumentCatalog`; bootstrap wiring of `LangGraphAssistant` with
`SearchPassages`, the catalog, `build_chat_model(settings)`, `LlmScopeClassifier` and
`TraceCallbacks(settings, [ModelKpiCallback(...)])`; `AskQuestion` workflow use case (retrieve, one model
call, `finalize_answer`) behind the same `Assistant` port, selected by
`PROCUREMENT_QA_ENGINE=workflow`; `POST /api/chat` inbound adapter (SSE events
`step`, `token`, `final`, `error`); `scripts/eval.py` behind `make eval`: uploads the
fixtures if missing, runs every `docs/eval/golden-*.yaml`, prints a table per set, and
with Langfuse enabled syncs datasets and records a Langfuse experiment with the
scores from `evaluation/scoring.py`.

Acceptance criteria:
- Answers include `[n]` markers; markers that point to no source are removed; the
  `final` event lists document id, page, bboxes and source tag for each kept marker,
  and the answer kind.
- An out-of-scope question returns the refusal with no agent or tool call (visible in
  the trace); `golden-scope.yaml` scores 100% on `scope`.
- An answer stating a value without a valid citation is replaced by "not found"
  (`finalize_answer`); `golden-cross-document.yaml` `x-wrong-part` passes.
- An answer that uses a vision-model source says the value is approximate.
- Each source carries its document name and revision; with two revisions selected
  (ESD5581 Rev 6 + Rev 10), a differing value is reported per revision (`esd-vbr-both`).
- Provider down or 429 after retries returns an `error` event with a readable message.
- With `observability` on, one question is one Langfuse trace showing `scope_guard`,
  each `agent` and `tools` step, and `finalize`; no API key appears in any trace.
- `make eval` runs with Azure OpenAI (default) and with `LLM_PROVIDER=ollama`, for both
  engines (`agent`, `workflow`), and prints retrieval hit rate, page accuracy, answer
  match, not-found and scope accuracy, tool calls and latency per set; v1 target is
  90% / 90% / 80% on every set, 100% scope, and zero `reject` hits on ESD5581.
- With Ollama, a prompt with 8 sources is not truncated (context length 16k).

## Phase 5: Web UI v1 (upload, chat, citations, viewer)

**Command:**
`/ship-feature Phase 5 from docs/build-plan.md: React UI with upload, document list, streaming chat with citations, and PDF viewer that jumps to and highlights cited regions`

Scope: document sidebar with status polling; upload with drag-and-drop; chat
panel on `POST /api/chat` (SSE: step labels while the agent works, streamed tokens,
then the `final` answer replaces the text); citation chips; `react-pdf` viewer; highlight overlay from
normalized bboxes; frontend tests with Vitest. **Structure for the later microfrontend
split** (architecture 4.4): `frontend/src/features/{library,assistant,viewer}/` with no
imports between features, `frontend/src/shared/` (API client, UI primitives, typed
event bus such as `citation:open`), and `App.tsx` as a shell that only lays out and
routes. Settings only through `config.ts` from `frontend/.env`.

Acceptance criteria:
- Clicking a citation scrolls the viewer to that page and draws the box within 1%
  of the source position at any zoom level.
- Ingestion status updates without reload; failed documents show the error.
- Answer kinds are visible: general knowledge and "not found" answers are styled
  differently from cited ones; refusals show the scope message.
- Works in current Chrome and Firefox.
- A lint rule or test fails if one feature folder imports another (boundaries for the
  future microfrontends).

## Phase 6: Diagram mode

**Command:**
`/ship-feature Phase 6 from docs/build-plan.md: diagram mode with region selection, server-side crop rendering, words-in-region grounding and vision-model answers`

Scope (diagram context): reuse library's `PdfiumRenderer` (add words-in-region)
through Diagram's `PageRenderer` port; `OpenAICompatVision` adapter (image sent as base64 data URL); `AskAboutRegion` use case using `DocumentFileLocator`
(wired to library's `DocumentFiles`); `POST /api/documents/{id}/regions/ask`; UI toggle,
drag-select, snap-to-detected-figure, answer card with the crop thumbnail.
Agent integration: wire `AskAboutRegion` to qa's `RegionQuestionAnswerer`, so chat
messages sent in diagram mode carry the selected region and the agent gets the
`ask_about_selected_region` tool (already in the graph).

Acceptance criteria:
- Selecting the pinout figure on page 1 and asking "which pin is CLK?" answers pin 6.
- Region bboxes outside `[0,1]` or with zero area return 422.
- Crops are capped at 1,600 px on the long side.
- The answer card shows the exact crop the model received and the "verify" label.
- In chat with a region selected, the agent calls `ask_about_selected_region`, and the
  answer cites the selected box (highlighted like any other citation).

## Phase 7: Retrieval quality + swap demonstration (Milvus)

**Command:**
`/ship-feature Phase 7 from docs/build-plan.md: Milvus VectorIndex adapter, neighbour-chunk expansion, optional reranker, and eval comparison report`

Scope: **`MilvusVectorIndex` adapter** (`pymilvus`; one collection with `chunk_id`
primary key, `document_id` scalar field and a 1024-dim float vector, HNSW + COSINE;
search with a `document_id in [...]` filter; delete by filter) selected with
`PROCUREMENT_VECTOR_STORE=milvus`; new add-on file `compose.milvus.yml` (Milvus standalone 2.6.x with etcd and MinIO, pinned tags, no published ports, volumes) so the core stack stays pgvector-only; contract tests
run against Milvus Lite (embedded, no containers) so `make ai-test` needs no Milvus
server, plus one integration test against the compose service; a "rebuild vector
index from Postgres chunks" command; neighbour expansion (previous/next chunk of the
same section for table and short prose hits); optional `Reranker` port with a
`bge-reranker-v2-m3` adapter (flag); eval report comparing pgvector vs Milvus,
expansion on/off and reranker on/off. Keep only changes that improve the eval.
Optional stretch: a `MilvusKeywordIndex` using Milvus BM25 full-text search.

Acceptance criteria:
- `MilvusVectorIndex` passes the same shared contract test as `PgVectorIndex`.
- Switching `VECTOR_STORE` to `milvus` and rebuilding gives eval scores within 2
  points of pgvector on every set, with no code change outside the adapter and
  `bootstrap`.
- Deleting a document removes its vectors from Milvus; search never returns ids from
  unselected documents.
- With Milvus down, `/api/ready` reports it and questions return a readable error.
- The comparison table is the capstone evidence that adapters really are swappable.

## Phase 8: Hardening

**Command:**
`/ship-feature Phase 8 from docs/build-plan.md: readiness checks, KPI coverage check, conversation history, and backup/restore script`

Scope: `/api/ready`; check every KPI in `shared/kpis.py` is emitted somewhere (a test
over the catalog); conversation
history with LangGraph's Postgres checkpointer (`langgraph-checkpoint-postgres`, thread
id = conversation id, also used as the Langfuse session id); `make backup` /
`make restore` (pg_dump + blobs; Langfuse data is optional to back up); resource
limits in compose.
Add auth here only if you decide to go multi-user.

## Phase 9: Personas and procurement tools (single agent)

**Command:**
`/ship-feature Phase 9 from docs/build-plan.md: personas as system prompts and new read-only tools on the same LangGraph agent`

Scope: persona setting per conversation ("hardware engineer": design margins,
derating, application notes; "buyer": lifecycle, package and ordering codes, revision
differences), implemented as extra system-prompt sections on the same graph; new tools
only where a context provides them (part catalog, sourcing; see architecture 3.5);
persona-specific questions added to the golden sets.

Acceptance criteria:
- Same graph, same scope guard and citation gate for every persona.
- Each persona scores at least as well as no persona on the existing golden sets.

## Phase 10 (conditional): Multi-agent supervisor

Only if phase 9 evals show one agent choosing the wrong tools or mixing persona
duties. Scope: a LangGraph supervisor that routes to specialist sub-graphs
(datasheet researcher, diagram reader, sourcing), each with its own tools and the same
citation gate. Accept only if it beats the single agent on the golden sets by a margin
worth its extra latency and cost (report all three from Langfuse).

## Phase 11 (last): Metrics stack: OpenTelemetry, Prometheus, Grafana

Start only when phases 1 to 8 work end to end; the KPIs already exist as log lines.

**Command:**
`/ship-feature Phase 11 from docs/build-plan.md: OtelTelemetry adapter, OTel Collector, Prometheus and Grafana with dashboards from the KPI catalog`

Scope: `OtelTelemetry` adapter for the `Telemetry` port (OpenTelemetry SDK, one
instrument per catalog entry, OTLP export), selected by `PROCUREMENT_OTEL_ENABLED`;
FastAPI and psycopg auto-instrumentation using the incoming `traceparent`, so span
trace ids equal app_tid; OpenTelemetry Collector,
Prometheus and Grafana in a new add-on file `compose.monitoring.yml` (all ports
on 127.0.0.1); provisioned dashboards: API (rate,
errors, latency), ingestion (stage durations and failures, OCR share), models (calls,
failures, 429s, latency, tokens per provider), assistant (questions by outcome,
refusal and not-found rate, gate replacements, tool calls), retrieval (empty rate,
latency by vector store); alert rules for error rate, model failures and stuck jobs.
Optional: Loki (logs searchable by app_tid) and Tempo (HTTP and DB spans), with
Grafana links from a trace to the Langfuse trace of the same id.

Acceptance criteria:
- No code outside `bootstrap/` changes to switch from JSON-log KPIs to OpenTelemetry.
- Every KPI in `shared/kpis.py` appears in Prometheus with its declared labels only.
- One question's app_tid finds its logs, its Postgres job (for uploads), its Langfuse
  trace and (with Tempo) its spans.
- Adding `compose.monitoring.yml` to `COMPOSE_FILE` brings up the metrics stack; the core stack runs unchanged without it.

---

## After v1 (ideas, not planned)

- **Microfrontends** (decided target, architecture 4.4 and ADR 17): split
  `frontend/src/features/*` into separately built and deployed apps composed by a
  shell (Vite Module Federation or import maps), each with its own `.env.example`,
  Dockerfile and CI job. Do it when a second team or an independent release cadence
  appears, or when catalog/sourcing UIs are added.

- Parametric extraction: turn electrical-characteristics tables into structured rows
  (`parameter, symbol, min, typ, max, unit, condition`) for "compare stability across
  these 5 oscillators" queries.
- FAISS, Qdrant or Azure AI Search `VectorIndex` adapters (one file each).
- MinerU adapter for formula-heavy documents.
