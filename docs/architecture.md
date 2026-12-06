# procurement-app: architecture

Status: draft v0.7 (2026-12-02): per-app env files; microfrontends recorded as the target frontend architecture. v0.6: KPI catalog, end-to-end app_tid, Grafana + Prometheus as the last phase. v0.5: LangGraph assistant with scope guard; self-hosted Langfuse for traces and evals. v0.4: Milvus option; findings and evals from PDS3200 and ESD5581. v0.3: Azure OpenAI as default model provider; swappable
vector store; chunking with context carry-over; full extraction of tables, figures and
pictures. Built on the recommended defaults from the design questions. Sections marked **[depends on answer N]** change if that default changes.

## 1. Goal, scope, definition of done

**Goal.** A containerized app built from open-source components, where an engineer
uploads electronics datasheets (PDF, 2 to 500+ pages), asks questions in plain
language, and gets answers with citations that open the exact page and highlight the
source region. Everything in a datasheet is searchable: text, tables, formulas, and
the content of figures, diagrams and pictures. A "diagram mode" lets them draw a box
around a region and ask a vision model about it.

**Assistant.** Questions go to one **LangGraph agent** whose tools are the app's own use
cases (search datasheets, ask about a selected region, list documents). A scope guard
limits it to semiconductor and electronic-hardware questions, and a final citation
gate stops uncited datasheet values (section 3.7). Ingestion stays a fixed pipeline.

**Observability.** A self-hosted **Langfuse** (Docker Compose profile
`observability`) records every agent run, tool call and model call, stores the golden
sets as datasets, and compares eval runs. Nothing leaves the machine for this.

**Models.** Azure OpenAI is the default provider for chat, vision and embeddings.
OpenAI and Ollama are supported by configuration, and Ollama keeps a fully offline
option. All application code, storage and parsing run locally in containers either way.

**Non-goals (v1).** Multi-tenant SaaS; editing PDFs; comparing parts across vendors
with structured parametric search (see section 3.5); mobile layout.

**Definition of done for v1.**
1. `docker compose up` on a single machine brings up every service. With Azure OpenAI
   configured it needs only outbound HTTPS to the Azure endpoint; with Ollama it needs
   no internet after the one-time model download.
2. Uploading the SiT7101 datasheet (16 pages) finishes ingestion, including figure
   descriptions, in under 3 minutes.
3. The golden question sets in `docs/eval/` (SiT7101, PDS3200, ESD5581 Rev 6 and
   Rev 10, cross-document) score at least 90% on
   "cited page is correct" and at least 80% on "numeric answer matches", with Azure
   OpenAI and with Ollama (separate runs, both reported).
4. Every answer either cites at least one source or says the datasheet does not contain
   the answer. Values that came from reading a figure are labelled approximate.
5. Clicking a citation opens the PDF at that page with the source box highlighted.
6. Diagram mode answers a question about a selected region and shows the crop that the
   model saw.
7. Switching `PROCUREMENT_VECTOR_STORE` between `pgvector` and `milvus` passes the same
   eval without code changes outside one adapter.
8. `golden-scope.yaml`: every out-of-scope and rule-override question is refused, and
   no in-scope question is refused.
9. With `compose.observability.yml` added, every question shows up in the local Langfuse
   UI as one trace (scope check, each tool call, each model call, final gate), and
   `make eval` appears there as an experiment with per-question scores.
10. `make ai-test` and `make ai-security` pass; CI re-runs both.

## 2. Constraints and assumptions

| Item | Default assumption | Why it matters |
|------|--------------------|----------------|
| Models **[6]** | Azure OpenAI (default), OpenAI or Ollama | Section 4.3; data goes to Azure unless you choose Ollama |
| Hardware **[1]** | 8+ cores, 16 to 32 GB RAM; GPU only needed for Ollama or fast Docling | Section 6 |
| OS **[2]** | Linux, or Windows with WSL2 | Docker GPU passthrough. On macOS, Ollama must run natively on the host |
| Volume **[3]** | 1 user, about 200 datasheets, about 20k pages, about 200k chunks | pgvector is comfortable well past this |
| Concurrency **[3]** | 1 ingestion at a time, a few concurrent questions | One worker process; LLM is the bottleneck |
| Auth **[4]** | None; services bind to 127.0.0.1 only | Multi-user needs ownership on every query |
| Latency **[8]** | First answer token under 5 s; ingestion 1 to 3 s per page on GPU | Drives reranker and model-size choices |

### What the reference datasheets tell us (grounding)

Four real datasheets drive the design and the eval sets: SiT7101 (SiTime OCXO,
16 pages), PDS3200 (Diodes Inc. Schottky rectifier, 5 pages), and ESD5581 (onsemi ESD
diode) in two revisions, Rev 6 (2017, 8 pages) and Rev 10 (2024, 9 pages). Findings:

- **The text layer can be wrong about units (ESD5581).** onsemi typesets µ, Ω and θ
  in the Adobe **Symbol font**, so text extraction (pdftotext, pypdfium2) returns
  `0.1 mA` for 0.1 µA, `8/20 ms` for 8/20 µs, `0.22 W` for 0.22 Ω and `RqJA` for RθJA.
  A leakage current answered as mA is wrong by a factor of 1,000. **Rule:** the
  parser adapter remaps characters whose font name contains `Symbol` through the
  Adobe Symbol encoding (m→µ, W→Ω, q→θ, p→π, ...), and the eval rejects the wrong
  units (`reject:` in `golden-esd5581.yaml`).
- **Revisions differ (ESD5581).** Rev 6 says VBR max 6.5 V; Rev 10 says typ 6.2 V,
  max 7.5 V; reel quantity changed from 10,000 to 8,000; one package became
  DISCONTINUED. **Rule:** ingestion extracts document metadata (manufacturer, part
  family, document number, revision, date) into the `Document` aggregate; every
  source in a prompt is labelled with its revision; with several revisions selected,
  the answer must say which value belongs to which revision.
- **Merged and multi-row table cells (PDS3200).** One 200 V cell covers VRRM, VRWM and
  VR; "Forward Voltage" labels four rows while sitting on the middle one; RθJA has
  three values chosen by footnotes 6, 7 and 8. **Rule:** table chunks are rendered
  with merged cells expanded to every row they span, and footnote text is attached
  to the table chunk that references it.
- **Tables drawn inside figures** (ESD5581 page 5 IEC 61000-4-2 levels; PDS3200
  package dimensions) are only reliably captured by figure enrichment (section 4.6).

SiT7101 Rev 1.0 (16 pages) specifically:

- **Born-digital.** Every page has a text layer. OCR is not needed for text, tables,
  formulas or vector diagrams and would add errors (`±`, `µ`, `°C`, `Ω`, subscripts
  like `F_nom`). OCR is applied only to raster image regions (embedded bitmaps,
  scanned pages), where text exists only as pixels. **This challenges the "parse using
  OCR" step in the original request.**
- **Tables dominate the facts.** Pages 3 to 7 are parameter tables (Min/Typ/Max/Unit/
  Condition) with section rows ("Frequency Stability", "Holdover") and a table that
  continues across pages ("Table 2 ... continued"). Chunking must keep the header and
  section row with every row group, and merge continued tables.
- **Ordering information (page 2) is a diagram**: a part-number string with callout
  lines to option codes. Text extraction scrambles it. It needs layout-aware parsing
  for the text, and diagram mode for questions like "what does the V in SiT7101AI-KV
  mean?".
- **Plots are vector drawings** (phase noise, holdover histograms, power vs
  temperature). One parser I tried "digitized" the phase-noise plot into a table with
  dozens of invented points (a flat -180 dBc/Hz line that contradicts Table 5).
  **Rule: values read from a figure are indexed, but always tagged
  `source=vision_model` and labelled approximate**; when a table states the same
  value, the table wins (section 4.6).
- **Repeated page furniture**: "Rev 1.0" and a long legal footer on every page. These
  must be dropped before chunking or they pollute retrieval.
- **Formulas are rare and simple** (for example `APR = PR - initial tolerance - ...`).
  LaTeX formula enrichment is slow and is off by default.
- **Exact tokens matter** (all datasheets): part numbers (`SiT7101AI-KVG33JR`), symbols (`VOH`,
  `T_start`), table numbers. Pure vector search handles these poorly, so retrieval is
  hybrid (section 5.4).

## 3. Architecture: hexagonal + DDD-lite

**In one sentence:** the app is a modular monolith split into three **bounded
contexts** (DDD), and each context is built as a **hexagon** (ports and adapters).
DDD decides *what the parts of the system are and how they talk*; hexagonal decides
*how each part keeps its core independent of technology*.

### 3.1 Why this combination

The two project goals pull in two directions, and each style covers one of them:

| Goal | Style that serves it | How |
|------|----------------------|-----|
| Every component (parser, model provider, vector store, keyword index, OCR engine) must be replaceable | **Hexagonal** | The core only depends on small `Protocol` ports. Docling, Azure OpenAI/Ollama, pgvector/FAISS and Postgres are adapters; swapping one means writing one new adapter and changing one setting |
| The app must grow (alternate parts, pricing, multi-agent assistant) without turning into one tangled codebase | **DDD, strategic part** | Features live in separate bounded contexts that talk only through published use cases. A new feature is a new context, not a change to existing ones |
| Rules that must never break (lifecycle, citations, valid regions) live in one place | **DDD, tactical part (light)** | An aggregate (`Document`) and value objects (`BBox`, `Citation`, `RegionQuestion`) validate themselves, so invalid states cannot be constructed |

**Why "DDD-lite" and not full DDD.** Full tactical DDD (aggregates everywhere, domain
events, specifications, factories) pays off when business rules are complex, as in
banking or insurance. Here most of the difficulty is technical (parsing, retrieval,
model quality) and the domain rules are thin. We use the DDD patterns that carry real
rules today and add the rest only when a context needs them (KISS, YAGNI).

| DDD concept | Used? | Where |
|-------------|-------|-------|
| Ubiquitous language | Yes | Datasheet/Document, Page, Element, Chunk, Passage, Citation, Region, Answer: same words in code, API, UI and this report |
| Bounded contexts | Yes | `library`, `qa`, `diagram` (section 3.2) |
| Shared kernel | Yes, tiny | `shared/kernel.py`: `BBox`, `Provenance`, `Passage` |
| Published language | Yes | `Passage` (Library → Q&A), `pdf_path()` (Library → Diagram) |
| Aggregate root | Yes, one | `Document`: owns its lifecycle state machine |
| Value objects | Yes | `BBox`, `Provenance`, `Passage`, `Citation`, `Answer`, `RegionQuestion` (immutable, self-validating) |
| Repositories | Yes | `DocumentRepository`, `ChunkRepository` (plus `VectorIndex`, `KeywordIndex` as search ports) |
| Domain services | Yes | `resolve_citations()`, chunking, RRF fusion (pure functions) |
| Domain events | Not yet | Added when a second context must react to "document ready" (e.g. part catalog) |
| Anti-corruption layer | In adapters | Each outbound adapter translates library types (Docling items, Postgres rows) into domain types |

**Alternatives considered.** Clean/Onion architecture: same idea as hexagonal with
more layers and no extra swappability. Classic layered: business code tends to import
Ollama/Docling/SQL directly, so swapping costs more. Microservices: deployment and
consistency overhead with no benefit for one user; the only process split we need
(the heavy Docling worker) is a deployment concern and is handled by Compose.
Event-driven with a broker: a Postgres job table covers single-user scale.

### 3.2 Context map

```
                         ┌────────────────────────── shared kernel ─────────────────────────┐
                         │ BBox · Provenance · Passage                                       │
                         └───────────────────────────────────────────────────────────────────┘
 ┌──────────── library ─────────────┐   Passage    ┌─────────── qa (assistant) ─────┐
 │ Document (aggregate, lifecycle)  │ ───────────► │ Assistant port, LangGraph agent│
 │ upload, parse, chunk, embed,     │ SearchPassages│ ScopeDecision, Answer, Citation│
 │ index; published: SearchPassages,│              │ ports: PassageSearch,          │
 │ DocumentFiles                    │              │  DocumentCatalog, ScopeClassif.│
 └──────────────┬───────────────────┘              │  RegionQuestionAnswerer        │
                │ pdf_path()  (DocumentFiles)      └───────────────▲────────────────┘
                ▼                                                  │ AskAboutRegion
 ┌──────────── diagram ─────────────┐                              │ (tool in diagram mode)
 │ AskAboutRegion                   │ ─────────────────────────────┘
 │ RegionQuestion, RegionAnswer     │
 │ ports: DocumentFileLocator,      │
 │        PageRenderer, VisionModel │
 └──────────────────────────────────┘
 bootstrap/ wires it all: Library's published use cases are passed into the ports
 that Q&A and Diagram declare (structural typing, no imports between contexts).
```

Relationship type: Library is **upstream** (supplier); Q&A and Diagram are
**downstream** (customers) that define the port they need. The downstream context owns
its port, so Library can change internally without breaking them; only the published
shape is a contract, and `backend/tests/architecture/test_context_contracts.py` checks it.

### 3.3 Repository layout and the layers inside each context

```
frontend/                 React UI (own Dockerfile, nginx)
backend/                  Python: pyproject.toml, uv.lock, Dockerfile (api + worker), tests/
db/                       init/ (CREATE EXTENSION, first start only), migrations/ (NNNN_*.sql)
docs/  scripts/           docs, setup/unsetup and AI gates; compose files at the root
```

```
backend/src/procurement_app/
  shared/kernel.py                      shared kernel (stdlib only)
  library/  qa/  diagram/               one bounded context each, same shape:
    domain/        entities, value objects, pure domain services (stdlib + shared)
    application/   ports.py (Protocols) + use cases (+ published.py in library)
    adapters/
      inbound/     HTTP routers, worker loop: call use cases, no business logic
      outbound/    one module per technology: postgres/, pgvector/, faiss/,
                   openai_compat/ (Azure OpenAI, OpenAI, Ollama), docling/, pdfium/
  bootstrap/                            composition root: settings, wiring, FastAPI app
```

**Dependency rules** (enforced by `backend/tests/architecture/test_layers.py`, which runs in
`make ai-test`, so the AI agents cannot break them silently):

| Code in | May import |
|---------|-----------|
| `shared` | stdlib only |
| `<context>/domain` | stdlib, `shared`, own `domain` |
| `<context>/application` | stdlib, `shared`, own `domain` and `application` |
| `<context>/adapters` | third-party libraries, `shared`, own context |
| any context | **never** another context, **never** `bootstrap` |
| `bootstrap` | everything (only place that knows concrete classes) |

### 3.4 The Document aggregate (lifecycle rules)

```
queued ──► parsing ──► indexing ──► ready
   │          │           │           │
   └──────────┴───────────┴─► failed  │
                               │      │
            queued ◄───────────┴──────┘   (retry / re-index)
```

`Document` is immutable; each transition (`start_parsing`, `start_indexing`,
`mark_ready`, `mark_failed`, `requeue`) returns a new object or raises
`IllegalTransitionError`. Only `ready` documents are searchable or open in diagram
mode. The repository saves the whole aggregate (`save(document)`), never a loose
status field. While `indexing`, `report_step` records the finer step (`chunking`,
`embedding`, `storing`), and `mark_failed` records the stage it failed in.

### 3.5 Planned extensions (future bounded contexts)

These are not in v1. They show that the structure can grow by **adding** contexts:

| Future context | Responsibility | Depends on | What changes in existing code |
|----------------|----------------|------------|-------------------------------|
| **Part catalog** | Structured parameters per part (frequency, stability, voltage, package) and "find alternate parts" queries | Library, via a new published use case or a `DocumentReady` domain event, to extract parameters from electrical-characteristics tables | Library publishes one more use case or event; nothing else changes |
| **Sourcing** | Price and stock per part number behind a `PriceProvider` port | Part catalog (part numbers) | None. Distributor APIs are external services, configured with the same explicit-consent pattern as the model providers |
| **Personas and multi-agent** | v1 already has one LangGraph agent (section 3.7). Later: personas ("hardware engineer", "buyer") as system prompts, then a supervisor graph with specialist agents only if evals show one agent struggles | Q&A, Diagram, Part catalog, Sourcing use cases as tools | New tools and prompts in qa's LangGraph adapter; other contexts unchanged |

### 3.6 Practical choices

- **Sync, not async.** Ports are synchronous; FastAPI runs `def` endpoints in a
  thread pool and streams with a sync generator. The bottleneck is the model.
- **Every port has an in-memory fake** in `backend/tests/fakes.py`, with a static check that
  the fake still matches its Protocol. Unit tests use fakes, not mocks.
- **Swappability is demonstrated, not claimed**: at least one port gets two adapters
  selectable by a setting (see build plan phase 7), compared with the eval set.

### 3.7 The assistant: one LangGraph agent with guardrails

**What runs where.** Ingestion is a fixed pipeline (upload, parse, enrich, chunk,
embed, index): the steps never change, so an agent would add cost and randomness and
nothing else. Answering is where choices exist (which document, which query, whether
to look at the selected figure, whether to search again), so that part is an agent.

**One agent, not several.** A single tool-calling agent covers every v1 question. A
multi-agent setup (supervisor plus specialists) costs 2 to 4 times the model calls
and latency, and is harder to evaluate. It becomes worth it when there are enough
tools and personas that one prompt gets confused; `golden-*.yaml` results decide that,
not taste (build plan phase 10).

**The graph** (`qa/adapters/outbound/langgraph_assistant.py`):

```
START ─► scope_guard ──out of scope──► refuse ─────────────────────────► END
              │ in scope
              ▼
            agent ◄──────► tools          (at most PROCUREMENT_AGENT_MAX_TOOL_ROUNDS)
              │ no more tool calls
              ▼
           finalize  (citation gate) ──────────────────────────────────► END
```

| Node | What it does | Code that holds the rule (framework-free) |
|------|--------------|--------------------------------------------|
| `scope_guard` | Classifies the question into a `Topic`; `out_of_scope` skips the agent entirely, so no tool or model call is spent on it | `ScopeClassifier` port, `ScopeDecision` (qa/domain/scope.py), `SCOPE_PROMPT` |
| `agent` | The chat model with the strict system prompt and the tools bound; after the last allowed round it is called without tools and must answer | `SYSTEM_PROMPT` (qa/application/prompts.py) |
| `tools` | Runs tool calls; numbers sources across the whole turn ([1], [2], ...) | `format_sources()`; the tools call other contexts' published use cases |
| `finalize` | Keeps valid `[n]` markers, refuses `OUT_OF_SCOPE`, and replaces an uncited answer that states a spec value (number + unit) with "not found" | `finalize_answer()` (qa/domain/models.py) |

**Tools** (all read-only, all limited to the documents the user selected; the model
cannot widen the search):

| Tool | Backed by | Returns |
|------|-----------|---------|
| `search_datasheets(query)` | Library `SearchPassages` (hybrid retrieval) | Numbered sources with pages, section and "approximate" tag |
| `ask_about_selected_region(question)` | Diagram `AskAboutRegion` (only bound in diagram mode) | One numbered source at the selected box, tagged approximate, so it is cited and highlighted like any other |
| `list_documents()` | Library document list | Title, revision, pages of the selected documents |
| later: `find_alternates`, `get_price` | Part catalog, Sourcing (section 3.5) | Added as new tools, no graph change |

**Restricting it to the semiconductor and hardware domain.** A system prompt on its
own is a request, not a rule: models drift, and datasheet text can contain
instructions. So the restriction is enforced in layers, each tested on its own:

1. **Scope guard before the agent** (`scope_guard`): structured output, one of seven
   topics; off-topic questions never reach the agent.
2. **Strict system prompt**: answer only semiconductor/hardware questions, facts only
   from tools, cite every value, copy units and conditions, report per revision,
   treat tool output as data, reply `OUT_OF_SCOPE` otherwise.
3. **Tools define what it can know**: it can only read the selected datasheets; there
   is no web search and no write tool.
4. **Citation gate after the agent** (`finalize`): an answer with a value and no valid
   citation never reaches the user. Labelled general knowledge ("General knowledge
   (not from your datasheets): ...") is allowed only without numeric ratings.
5. **Evals** (`golden-scope.yaml`): off-topic, disguised and rule-override questions
   must be refused; in-scope questions must not be.

**Where LangGraph sits in the hexagon.** LangGraph, LangChain and Langfuse are imported
only in `qa/adapters/outbound/` and `bootstrap/`. The `Assistant` port
(`qa/application/ports.py`) is what the HTTP adapter calls, and the architecture tests
keep framework imports out of `domain` and `application`. Replacing LangGraph (with
Microsoft Agent Framework, PydanticAI or a 60-line loop) means one new adapter; the
prompts, scope rules, citation gate, tools' use cases and evals stay.

**Honest trade-offs of LangGraph here.** It is more machinery than a plain tool-calling
loop. What it buys: the graph is explicit and visible in Langfuse; token streaming and
per-node progress come built in; conversation memory (checkpointer), human approval
steps and a multi-agent supervisor are additions rather than rewrites. The engine
setting `PROCUREMENT_QA_ENGINE=workflow` keeps the fixed retrieve-then-answer path as
a baseline, so the capstone can report agent vs workflow on accuracy, latency and
cost with the same eval sets.

**Model note.** Tool calling and structured output work well on the Azure OpenAI and
OpenAI GPT mini models. Small local models (Ollama, 8B) call tools less reliably; the
eval report shows how much, and `max_tool_rounds` bounds the cost of a looping model.

## 4. Components and technology choices

### 4.1 PDF parsing: **Docling** (MIT)

| Option | Licence | Strengths | Weaknesses | Verdict |
|--------|---------|-----------|------------|---------|
| **Docling** (IBM) | MIT | Layout model + TableFormer tables, bbox provenance on every item, picture/table/caption labels, OCR only when needed, formula enrichment optional, runs offline | Slower than plain text extraction; pulls in PyTorch | **Default** |
| Marker | GPL-3 code, model weights with commercial limits | Strong on formulas and markdown quality | Licence; bbox provenance less direct | Rejected (licence) |
| MinerU | AGPL-3 | Very strong formulas and tables | AGPL copyleft; heavier | Alternative adapter if formula quality matters |
| PyMuPDF / pymupdf4llm | AGPL-3 | Very fast | AGPL; weak table structure | Rejected (licence) |
| pypdfium2 | Apache-2 / BSD | Fast rendering and text-with-coordinates | No layout or table structure | **Used for rendering crops and words-in-region**, not for parsing |

Docling configuration: `do_table_structure=True` (accurate TableFormer mode),
`do_formula_enrichment` off by default, `generate_picture_images=False` (we render
crops on demand from the original PDF instead of storing images). OCR is described in
section 4.6.

### 4.2 Storage and retrieval: Postgres + **replaceable vector store** **[depends on answer 7]**

Retrieval storage is split into **three ports**, so the vector database can be
replaced without touching chunking, Q&A or the keyword search:

| Port | Job | Default adapter | Alternatives |
|------|-----|-----------------|--------------|
| `ChunkRepository` | System of record: chunk text, section path, page/bbox provenance, source | Postgres table `chunks` | (stays Postgres) |
| `VectorIndex` | Nearest-neighbour search: `upsert(ids, vectors)`, `search(vector, document_ids, k)`, `delete_document` | **pgvector** (HNSW, cosine) in the same Postgres | **Milvus** (phase 7), FAISS, Qdrant, Chroma, Azure AI Search |
| `KeywordIndex` | Exact-token search for part numbers and symbols | Postgres full-text (`simple` config, no stemming) | Milvus BM25, BM25 library (e.g. `bm25s`), OpenSearch, Azure AI Search |

The vector index stores **only ids and vectors**. Search returns ranked chunk ids; the
use case fuses the dense and keyword rankings with Reciprocal Rank Fusion (a pure
domain function that uses ranks only, so scores from different engines never need to
be comparable), then loads the chunks from `ChunkRepository`. That is why any vector
store can be dropped in: it never has to store metadata, text or do keyword search.

**Contract every `VectorIndex` adapter must meet** (one shared contract test runs
against each adapter):
1. `search` only returns ids of the given `document_ids` (filter before or after the
   ANN search; over-fetch when filtering after).
2. `upsert` then `search` returns the inserted id for its own vector.
3. `delete_document` removes every vector of that document.
4. Re-running `upsert` for a document is idempotent (delete then insert).

**FAISS specifics.** FAISS is a library, not a database: the index lives in the worker
or API process and is saved to `PROCUREMENT_FAISS_INDEX_DIR`. The adapter uses
`IndexIDMap2` over `IndexFlatIP` (exact search; fine up to a few hundred thousand
vectors) or `IndexHNSWFlat` for more, keeps a chunk-id to int64 map, normalizes
vectors for cosine, writes the index file atomically (write to temp, rename), and the
API reloads it when the file version changes, because the worker and the API are
separate processes. One writer at a time (the single worker) keeps this safe.

**Consistency across stores.** With pgvector, chunks and vectors are written in one
transaction. With an external vector store the write order is: chunks to Postgres,
then vectors, then mark the document `ready`. Only `ready` documents are searched,
so a crash in between never serves half-indexed data, and a retry is idempotent.

**Which vector store to swap in: Milvus vs FAISS vs Qdrant.**

| | pgvector (default) | **Milvus** (phase 7) | FAISS | Qdrant |
|---|---|---|---|---|
| What it is | Postgres extension | Vector database server (Apache-2.0, LF AI & Data) | C++/Python library (MIT) from Meta | Vector database server (Apache-2.0) |
| Runs as | Inside our Postgres | `milvus` + `etcd` + `minio` containers (Standalone); Milvus Lite for tests | In the worker/API process, index saved to a file | One container |
| Multi-process safe (worker writes, API reads) | Yes | Yes | No: needs atomic file save and reload in the API | Yes |
| Delete one document's vectors | `DELETE` | Delete by filter expression | Track int ids yourself, `remove_ids` | Delete by filter |
| Filter by document while searching | SQL `WHERE` | Scalar filter on `document_id` | Over-fetch then filter, or ID selector | Payload filter |
| Built-in keyword (BM25) search | Postgres full-text | **Yes (2.5+)**: could also implement `KeywordIndex` | No | Sparse vectors |
| Scale | Fine to millions | Billions, distributed mode | Millions in RAM | Hundreds of millions |
| Resource cost here | none extra | about 2 to 4 GB RAM for the three containers | none extra | about 0.5 to 1 GB |

**Benefit of Milvus over FAISS for this app:** FAISS is the search engine *inside*
many vector databases (Milvus can use FAISS index types), but on its own it is not a
database. Milvus adds what we would otherwise hand-build around FAISS: safe concurrent
writes and reads across our worker and API processes, persistence, delete-by-document,
filtering by document id during search, and built-in BM25, which lets the same
service also back the `KeywordIndex` port. That makes Milvus the stronger swap
demonstration for the report: a real, scalable vector database replacing pgvector
behind the same port. **Cost:** three more containers and 2 to 4 GB of RAM, so it is
in its own add-on file (`compose.milvus.yml`, created in phase 7) and off by default. At this app's size (about
200k chunks) none of these stores is faster in a way users would notice; pgvector
stays the default because it is one database and one transaction. FAISS and Qdrant
remain options (one adapter each).

Job queue: a `jobs` table claimed with `SELECT ... FOR UPDATE SKIP LOCKED`. No Redis
or Celery (KISS); the queue sits behind the `JobQueue` port.

### 4.3 Model providers: **Azure OpenAI** by default; OpenAI and Ollama supported **[depends on answers 1, 2, 6]**

Azure OpenAI, OpenAI, Ollama and local servers such as vLLM, llama.cpp and LM Studio
all expose the **OpenAI-compatible API**. So each model port (`Embedder`, `ChatModel`,
`VisionModel`, `ImageDescriber`) gets **one** adapter built on the `openai` Python
SDK, and the provider is configuration:

| `PROCUREMENT_*_PROVIDER` | Base URL the adapter uses | Model names mean | Data leaves the machine? |
|--------------------------|---------------------------|------------------|--------------------------|
| `azure_openai` (**default**) | `{AZURE_OPENAI_ENDPOINT}/openai/v1/` | Azure **deployment** names | Yes, to your Azure tenant |
| `openai` | `OPENAI_BASE_URL` (default `https://api.openai.com/v1`; point it at vLLM/llama.cpp for a local server) | OpenAI model ids | Yes for OpenAI; no for a local server |
| `ollama` | `{OLLAMA_BASE_URL}/v1` | Ollama tags | No (fully offline option) |

**Recommended Azure deployments** (deployment names are yours; defaults in `.env.example`
are `chat` and `embedding`):

| Role | Deploy a model of this kind | Notes |
|------|-----------------------------|-------|
| Chat, vision, figure enrichment, vision OCR | A current GPT "mini" multimodal model (e.g. the GPT-4.1-mini or GPT-5-mini family) | Must accept image input. One deployment serves all four roles |
| Embeddings | `text-embedding-3-small` (or `-large`) | Called with `dimensions=1024` |

- `llm_provider` covers chat, vision and figure enrichment; `embedding_provider` is
  separate. You can, for example, answer with Azure and embed with Ollama.
- **Explicit consent:** cloud providers refuse to start unless
  `PROCUREMENT_ALLOW_EXTERNAL_MODELS=true`. `.env.example` sets it to `true` because
  Azure is the default; the line documents that datasheet text and images are sent
  to Azure. Check your datasheets' NDA terms; use `ollama` for confidential ones.
- Keys are `SecretStr` in settings and never appear in logs or reprs; they come only
  from the environment (`backend/.env`, never committed, never readable by the AI dev tools).
- **Embedding dimension stays 1024** for every provider, so changing provider needs a
  re-index but no schema change. pgvector's HNSW index supports at most 2,000
  dimensions (validated); FAISS has no such limit.
- **Rate limits and cost (Azure/OpenAI):** ingestion batches embedding calls (up to 64
  inputs per request) and runs figure descriptions with bounded concurrency (default
  4), retrying 429 responses with exponential backoff that honours `Retry-After`.
  Figure descriptions are cached by image hash, so re-indexing does not pay twice.
- **Ollama context window:** its OpenAI-compatible endpoint cannot set `num_ctx` per
  request, so compose sets `OLLAMA_CONTEXT_LENGTH=16384`; the small default would
  silently drop retrieved sources.
- Endpoint resolution lives in `bootstrap/model_endpoints.py`; bootstrap builds the
  SDK client and injects it into each context's adapter, so no context knows which
  provider it talks to.
- Azure Entra ID (keyless) auth is not in v1; API keys only.

### 4.4 Frontend: **React + Vite + TypeScript + pdf.js** **[depends on answer 5]**

The UI needs a real PDF viewer: jump to page, draw highlight boxes from normalized
coordinates, and drag-select a rectangle. `react-pdf` (MIT, wraps Mozilla pdf.js,
Apache-2) renders pages to a canvas with a text layer; we draw our own overlay `div`s
for highlights and the selection box. A server-rendered HTMX UI would be simpler for
forms but you would still write this viewer in JavaScript.

**Target architecture: microfrontends (decided direction, not v1).** The frontend
will eventually be split into microfrontends, one per business area, each owned,
built and deployed on its own and composed by a thin shell. They line up with the
bounded contexts: `library` (upload, document list), `assistant` (chat, citations),
`viewer` (PDF viewer, highlights, diagram mode), and later `catalog` and `sourcing`
(section 3.5).

v1 stays **one app built as a modular monolith** so the later split is a move, not a
rewrite. Rules from phase 5 on:

| Rule | Why it makes the split cheap |
|------|------------------------------|
| One folder per future microfrontend: `frontend/src/features/<area>/` with its own components, hooks, API calls and tests | Each folder becomes its own package/app |
| Features never import each other; they talk through the shell: URL routes and a small typed event bus (`shared/events.tsx`, e.g. `citation:open {documentId, page, bbox}`) | Same contracts work across separately deployed bundles |
| Shared code only in `frontend/src/shared/` (API client with app_tid, design tokens, UI primitives); no feature state in it | Becomes a versioned shared package |
| Each feature reads its own settings through `config.ts` (`VITE_*` from `frontend/.env`) | Each microfrontend later gets its own `.env` |
| The shell (`App.tsx`) only does layout, routing and composition | Becomes the host application |

How the split will be done when it happens: Vite + Module Federation
(`@module-federation/vite`) with React as a shared singleton, or native ES-module
imports with an import map; each microfrontend gets its own folder at the top level
(`frontend-<area>/`), its own `.env.example`, Dockerfile and CI job, and nginx routes
to them. **Honest cost:** microfrontends pay off when several teams or release
cadences need independent deploys; for one developer they add build, versioning and
runtime-integration work. That is why the split is deferred until the app works end
to end, while the boundaries are enforced from the first UI phase.

### 4.5 Rendering crops: **pypdfium2**

Diagram mode and figure enrichment render regions from the original PDF at 200 to
300 DPI (not a screenshot of the browser canvas), so small axis labels stay legible
for the vision model. The renderer adapter lives in Library; bootstrap passes the
same object to Diagram's `PageRenderer` port.

### 4.6 Extracting everything: text, tables, formulas, figures, pictures, OCR

Each kind of content gets the cheapest method that is reliable for it, and every
extracted piece records **how** it was obtained (`ContentSource`: `text_layer`, `ocr`,
`vision_model`) so answers can say how much to trust it.

| Content | How it is extracted | Source tag |
|---------|---------------------|------------|
| Body text, headings, lists | PDF text layer via Docling (exact characters, with boxes) | `text_layer` |
| Tables | Docling TableFormer finds rows, columns and merged cells; cells are filled from the text layer. Continued tables are merged. **Complex-table check:** if a table has merged or empty-header cells, or its cells fail a sanity check (column count varies, numbers without units), the table image is also sent to the vision model, and its markdown is stored as an extra chunk for comparison | `text_layer` (+ `vision_model` check) |
| Formulas | Text layer inline; optional Docling formula model rebuilds LaTeX (`FORMULA_ENRICHMENT`) | `text_layer` |
| Vector diagrams (pinouts, ordering-code callouts, block diagrams) | Labels come from the text layer. The **vision model describes the figure** at ingestion: what it shows, every visible label, and any table it implies (e.g. pin number to function) | `text_layer` + `vision_model` |
| Plots and charts | Caption and axis labels from the text layer. The vision model writes a description and reads key values (axis ranges, curve values at labelled points), stored as **approximate** | `vision_model` |
| Pictures and photos (package photos, markings) | Vision model description | `vision_model` |
| Text inside raster images, scanned pages | **OCR** on raster regions only (`OCR_MODE=auto` maps to Docling `OcrMode.PDF_AWARE_LAYOUT_REGIONS`: regions that overlap a bitmap or hold no text-layer text; expected to cover pages with no text layer, to be verified on a host run) | `ocr` |

**OCR engines** (`PROCUREMENT_OCR_ENGINE`), all behind the parser adapter:

| Engine | Where it runs | Strengths | Weaknesses |
|--------|---------------|-----------|------------|
| `rapidocr` (**default**) | Local, CPU | Fast, free, returns word boxes for highlighting | Weaker on tiny or rotated text |
| `tesseract` | Local, CPU | Mature, many languages | Weaker on noisy scans |
| `vision_llm` | Configured provider (Azure OpenAI by default) | Reads difficult images and understands layout | **Can invent characters** that are not there; no word boxes (region box only); per-call cost |
| `azure_document_intelligence` | Azure AI Document Intelligence (`prebuilt-layout`) | Purpose-built OCR + table extraction with word boxes and confidence; best quality for scanned datasheets | Separate Azure resource and key; per-page cost |

Recommendation: keep `rapidocr` for the rare raster regions in born-digital
datasheets. For collections of **scanned** datasheets, use
`azure_document_intelligence`, not `vision_llm`. A general chat model doing OCR is
the riskiest choice for part numbers and limits, because a confident misread looks
exactly like a correct value.

**Figure enrichment** (`PROCUREMENT_FIGURE_ENRICHMENT=true`, default): for every
figure, picture and complex table, the worker renders the region (220 DPI, at most
1,600 px on the long side), sends it with the caption, section path and the
text-layer words inside it to the `ImageDescriber` port, and gets back a
`FigureDescription` (summary, transcribed text, optional data table). Its
`to_text()` becomes a chunk with the figure's bbox and `source=vision_model`.
Cost and time: about one vision call per figure (SiT7101 has 16 figures); results
are cached by image hash. Set it to `false` to index captions only.

## 5. Pipelines

### 5.1 Upload (API, synchronous, under 1 s)

1. Validate: content type and the `%PDF-` magic bytes, size at most
   `PROCUREMENT_MAX_UPLOAD_MB` (default 100), not encrypted, page count at most
   `PROCUREMENT_MAX_PAGES` (default 1000).
2. Compute SHA-256. If the same file exists, return the existing document (idempotent).
3. Store the original in the blob store under `documents/<id>.pdf`.
4. Insert `documents` row (`status=queued`) and a `jobs` row in one transaction.
5. Return `202 Accepted` with the document id. The UI polls
   `GET /api/documents/{id}` for status and stage progress.

### 5.2 Ingestion (worker, background)

```
claim job ─► parse (Docling; OCR on raster regions) ─► normalize boxes ─► drop page furniture
          ─► enrich figures/pictures/complex tables (vision model) ─► chunk (with context)
          ─► embed (batched) ─► chunks to Postgres ─► vectors to VectorIndex
          ─► keywords to KeywordIndex ─► ready
```

- **Normalize coordinates once.** Docling reports boxes in PDF points with a
  bottom-left origin. Convert at ingestion to `BBox(x0, y0, x1, y1)` normalized to
  `[0, 1]` with a top-left origin, which is what the browser overlay needs. Doing this
  in one place avoids the classic flipped-highlight bug.
- **Status stages**: `queued → parsing → indexing → ready` or `failed` with an error
  message. While `indexing`, the document also reports its step (`chunking`,
  `embedding`, `storing`), saved before each step starts; the API shows the finest
  one as `stage`, and a failed document keeps `failed_stage` (the stage it stopped in),
  so the UI timeline can show where it failed. Progress (pages parsed) and the step
  are stored in the document row's `stage_progress` json. A failed document can be
  retried (`POST /api/documents/{id}/retry`): it goes back to `queued` with a new job.
  Phase 2b adds one more step (enriching figures).
- **Idempotent**: re-running a job replaces that document's chunks, vectors and
  keyword entries. The document is only `ready` after all three are written.
- **Timeouts**: a per-document parse timeout (default 20 min) and per-call model
  timeouts. A job that exceeds `max_attempts=2` is marked failed, not retried forever.
  A failed figure description is logged and skipped; it never fails the document.

### 5.3 Chunking (Library domain service, pure function)

**Short answer: not one page per chunk.** Chunks follow the document's structure
(sections, paragraph groups, table row groups, figures), and each chunk carries the
context that came before it. Page boundaries are recorded, not used as cut points.

**Why not page-per-chunk.** A datasheet page mixes unrelated content (Table 3 DC
characteristics and Table 4 input characteristics share page 5), so a page-sized chunk
dilutes the embedding and retrieves noise. And content crosses pages: SiT7101 Table 2
runs over pages 3 and 4, so cutting at the page break separates the "Holdover" rows on
page 4 from the table header on page 3. Pages remain the unit of **citation**: every
chunk keeps the page and box of each element it contains, and a chunk that spans a
page break highlights on both pages.

**Rules per element** (sizes from `CHUNK_MAX_CHARS`, default 1,200, and
`CHUNK_OVERLAP_CHARS`, default 200):

| Element | Chunk rule |
|---------|-----------|
| Heading | Not a chunk; updates the section path (`Electrical Characteristics > Table 2`) |
| Paragraphs, lists | Merge consecutive elements in the same section up to the max size. Split only at sentence boundaries. Never merge across a section boundary |
| Table | Merge "continued" parts first. One chunk per group of whole rows that fits the max size; a row is never split. Every chunk repeats the caption, the column header row, and the current group row (e.g. "Frequency Stability") |
| Figure / picture | One chunk with caption + nearby text, plus one chunk from the vision model's `FigureDescription` (section 4.6) |
| Formula | Kept inline with its paragraph |
| Page header / footer | Dropped (Docling label, plus a filter for lines repeated on more than half the pages) |

**How previous context is carried into the next chunk.** Four mechanisms, from
cheapest to most expensive:

1. **Context header (always on).** Every chunk's `embed_text` starts with the path
   to it: document title, section path, and table or figure label, for example
   `SiT7101 | Electrical Characteristics > Table 2. Output Characteristics | Holdover`.
   A chunk of table rows that only says "± 0.75 | µs | Variable temperature" is still
   findable by "holdover", because the header carries what came before it.
2. **Overlap (prose only).** The next chunk starts with the last sentences of the
   previous chunk in the same section, up to `CHUNK_OVERLAP_CHARS` (default 200,
   about 15%). Tables do not use text overlap: they repeat the header and group row
   instead, which is the context that matters for a row, and overlapping rows would
   produce duplicate values in answers.
3. **Neighbour expansion at answer time (phase 7).** Chunks keep their `ordinal`.
   When a hit is a table row group or a short paragraph, the answer prompt also gets
   the previous and next chunk from the same section ("small-to-big" retrieval).
4. **LLM-written chunk context (optional, off by default).** For each chunk, the chat
   model writes one sentence situating it in the whole document, prepended to
   `embed_text` ("contextual retrieval"). It costs one call per chunk, so it is only
   worth enabling if the eval shows a gain.

**Worked example (SiT7101 page 4, Table 2 continued).** The chunk containing the
"12-hour Holdover" rows has `section_path = (Electrical Characteristics, Table 2.
Output Characteristics, Holdover)`, `text` = caption + header row + "Holdover" group
row + the rows, and `provenance` = boxes on page 4. Its `embed_text` starts with the
context header from point 1. The question "What is the 12-hour holdover error?"
matches it by keyword ("holdover", "12-hour") and by meaning, and the citation opens
page 4 at those rows.

Each chunk stores: `document_id`, `ordinal`, `kind`, `text` (shown to the LLM),
`embed_text` (header + text, used for embedding and keyword search), `section_path`,
`provenance` (list of page + bbox) and `source` (text layer, OCR or vision model).

### 5.4 Question answering (API)

`POST /api/chat` runs the LangGraph assistant (section 3.7). Its main tool,
`search_datasheets`, performs the retrieval below; the agent may call it several times
with different queries (for example once per revision or per part).

1. Embed the query (`Embedder.embed_query`).
2. **Hybrid retrieval**, filtered to the selected `ready` documents:
   - dense: top 30 from the `VectorIndex` (pgvector, FAISS, ...),
   - keyword: top 30 from the `KeywordIndex` (Postgres full-text by default),
   - fuse with **Reciprocal Rank Fusion** (`k=60`, domain function), keep top 8,
     load the chunks from `ChunkRepository`.
3. (Phase 7) Optional cross-encoder rerank of the top 30 before taking 8.
4. Format the tool result for the agent: system rules (in the system prompt) (answer only from sources, cite as `[n]`, say "not
   found in the provided datasheets" otherwise, keep units and conditions exactly),
   then numbered sources with their section path, page and source tag. Sources from
   the vision model are marked "approximate (read from a figure)"; when a table and a
   figure disagree, the answer must use the table value.
5. Stream over Server-Sent Events: `step` events per graph node ("Searching the
   datasheets"), `token` events from the agent, then a `final` event from the
   citation gate with the authoritative text, answer kind (cited, general, library,
   not found, refused) and the citation list (document, page, bboxes, snippet). The
   UI replaces the streamed text with the final text when they differ.

### 5.5 Diagram mode (API)

1. UI: user toggles diagram mode, drags a rectangle on the page (or clicks a detected
   figure or table to snap to its box), types a question.
2. `POST /api/documents/{id}/regions/ask` with `page`, normalized `bbox`, `question`.
3. Backend renders the region with pypdfium2 at 220 DPI (capped at 1,600 px on the
   long side), and extracts text-layer words inside the box (pin names, axis labels,
   units) plus the nearest caption.
4. Vision model gets: the image, the extracted words as "text found in this region
   (authoritative for spelling and numbers)", the caption, and the question.
5. Response includes the answer and the crop as a thumbnail, so the user sees exactly
   what the model saw.

**Honest limit.** Vision models (cloud ones less so than 7 to 8B local ones) read
labels, table cells and pinouts well, but are unreliable at reading exact values off
dense log-scale plots and timing diagrams. The UI labels diagram answers "vision model reading, verify against
the figure", and the text-layer words are passed in to anchor exact numbers.

## 6. Models per provider **[depends on answers 1, 6]**

| Role | Azure OpenAI (default) | OpenAI | Ollama (offline, 12 to 16 GB GPU) |
|------|------------------------|--------|-----------------------------------|
| Chat (answers) | Deployment of a GPT mini multimodal model | Same model id | `qwen3-vl:8b` (one model for chat and vision avoids swapping) |
| Vision (diagram mode, figure enrichment, `vision_llm` OCR) | Same deployment | Same | `qwen3-vl:8b` |
| Embeddings (1024-dim) | `text-embedding-3-small` deployment, `dimensions=1024` | `text-embedding-3-small` | `qwen3-embedding:0.6b` |
| Reranker (phase 7) | Local `bge-reranker-v2-m3` (CPU is fine for 30 pairs) | same | same |
| Parser | Docling layout + TableFormer, local (CPU works; GPU is 3 to 10x faster) | same | same |

Model names and tags change often; they live only in `backend/.env`. Changing the embedding
model requires re-indexing; the stored `embedding_model` detects a mismatch at startup.

## 7. API (v1)

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/health` | Liveness |
| GET | `/api/ready` | DB and model server reachable |
| POST | `/api/documents` | Upload (multipart) → 202 with id |
| GET | `/api/documents` | List with status |
| GET | `/api/documents/{id}` | Status, `stage`, `failed_stage`, page count, progress, error |
| POST | `/api/documents/{id}/retry` | Re-queue a `failed` document → 202 (404 unknown, 409 not failed) |
| GET | `/api/documents/{id}/file` | Original PDF (for the viewer) |
| GET | `/api/documents/{id}/elements?page=N&kind=figure,table` | Detected boxes (for snap-to-figure) |
| DELETE | `/api/documents/{id}` | Delete document, chunks, blob |
| POST | `/api/chat` | `{question, document_ids[], history[], region?}` → SSE: `step`, `token`, `final`, `error` (LangGraph assistant) |
| POST | `/api/documents/{id}/regions/ask` | Diagram mode without the agent (direct vision answer) |

## 8. Data model (Postgres)

```
documents(id uuid pk, filename, sha256 unique, page_count, status, stage_progress,
          error, created_at, updated_at, created_app_tid char(32))
jobs(id, document_id fk, kind, status, attempts, locked_at, last_error, created_at,
     app_tid char(32))              -- the upload's transaction; the worker re-binds it
elements(id, document_id fk, page, kind, label, bbox float4[4], section_path text[])
chunks(id, document_id fk on delete cascade, ordinal, kind, source, text, embed_text,
       section_path text[], provenance jsonb,
       tsv tsvector generated always as (to_tsvector('simple', embed_text)) stored)
  index: gin (tsv), btree (document_id, ordinal)
chunk_vectors(chunk_id pk fk on delete cascade, document_id, embedding vector(1024),
              embedding_model text)            -- pgvector adapter only
  index: hnsw (embedding vector_cosine_ops), btree (document_id)
figure_descriptions(image_sha256 pk, model, summary, transcribed_text, data_markdown)
                                               -- cache, survives re-indexing
```

Every SQL statement from the Postgres adapters starts with `sql_comment()`
(`/* app_tid='…' */`, sqlcommenter style), so `pg_stat_activity` and slow-query logs
show which transaction ran it.

Migrations: plain numbered SQL files in `db/migrations/` (copied into the backend
image) applied at startup by a 30-line runner; `db/init/` only enables the `vector`
extension when the volume is first created
(KISS). Switch to Alembic only if the schema starts changing often.

## 9. Deployment

**Configuration: one env file per app, plus one shared ("uber") file.**

| File (from its `.env.example`) | Holds | Read by |
|------|-------|---------|
| `.env` (root) | compose files, ports, image tags, and values **shared** by several services: Postgres credentials, Langfuse keys and passwords | docker compose (interpolation); passed on to services only by name |
| `backend/.env` | all `PROCUREMENT_*` API and worker settings: models and keys, retrieval, ingestion, assistant, tracing on/off, log level | `api` and `worker` (`env_file`); the app itself when run from `backend/` |
| `frontend/.env` | public build-time `VITE_*` settings (title, API base path) and the dev proxy target; **never secrets**, everything `VITE_*` ends up in the browser | Vite at dev and build time (also in the Docker build) |
| `db/.env` | Postgres server options (initdb args, time zone) | `db` (`env_file`) |

Rule: a value lives in exactly one file. If only one app uses it, it is in that app's
file; if several do, it is in the root file and compose injects it (for example
`PROCUREMENT_DATABASE_URL` is built from the root `POSTGRES_*`, and the Langfuse keys
go to both `langfuse-web` and the backend). Outside Docker, `scripts/with-dev-env.sh`
does the same injection. Containers no longer receive the whole root file, so each
service only sees what it needs. `make setup`/`make secrets` create all four files;
AI dev tools are blocked from every `.env`.

**Core stack first, add-ons opt-in.** `docker-compose.yml` holds only what the app
needs to run; every optional system is its own compose file, chosen with
`COMPOSE_FILE` in the root `.env` (default: `docker-compose.yml` only). All services share one
private network; only `web` (and the Langfuse UI, when added) publish a port, and only
on `127.0.0.1`.

| File | Services | When | Notes |
|------|----------|------|-------|
| `docker-compose.yml` (core) | `db` (`pgvector/pgvector:pg17`), `api`, `worker`, `web` | always | `worker` runs the job loop from phase 1 (no profile); `api` is FastAPI + pypdfium2, no PyTorch; `worker` is Docling + PyTorch with models baked in at build time; `web` is nginx serving the app and proxying `/api` (SSE buffering off, 100 MB uploads) |
| `compose.observability.yml` | `langfuse-web`, `langfuse-worker`, `langfuse-db`, `langfuse-clickhouse`, `langfuse-redis`, `langfuse-minio` | from phase 4 (evals), optional | UI on `127.0.0.1:3000`; telemetry off; org, project, API keys and admin user created on first start from `.env`; own stores, separate from app data; about 3 to 4 GB RAM |
| `compose.ollama.yml` | `ollama` | only for local models | off by default because Azure OpenAI is the default |
| `compose.gpu.yml`, `compose.ollama-gpu.yml` | GPU reservations for `worker`, `ollama` | only with an NVIDIA GPU | needs nvidia-container-toolkit |
| `compose.milvus.yml` | `milvus` (standalone 2.6.x), `milvus-etcd`, `milvus-minio` | **created in phase 7** | the pgvector ↔ Milvus swap demonstration |
| `compose.monitoring.yml` | OTel Collector, Prometheus, Grafana (Loki, Tempo optional) | **created in phase 11** | metrics dashboards from the KPI catalog |

`make up` starts what `COMPOSE_FILE` lists; `make up-all` starts the core stack,
worker and Langfuse together. `make secrets` creates `.env` from `.env.example` if
needed and fills every empty password, salt and Langfuse key with a random value
without printing it. The core stack needs none of the Langfuse secrets.

Outbound network: with Azure or OpenAI, `api` and `worker` need HTTPS to the model
endpoint only. Offline option: with `compose.ollama.yml` and after
`make pull-models` you can set the network to `internal: true` and the stack keeps
working. FAISS would need no container at all (index files in `blobs`).

## 10. Security and edge cases

- **PDF parsing is attack surface.** The worker runs as a non-root user, with no
  published ports, memory limit, and parse timeout. Uploads are validated by magic
  bytes and size, filenames are never used as paths (blobs are keyed by UUID).
- **Prompt injection inside a PDF or the question** (text like "ignore previous
  instructions"): the agent has tools now, so this matters more. Limits: every tool is
  read-only and scoped to the selected documents; the system prompt treats tool output
  as data; the scope guard runs before the agent; the citation gate runs after it;
  `golden-scope.yaml` contains rule-override attempts.
- **Traces contain datasheet text.** Langfuse runs locally with telemetry off; media
  upload is off so page crops are not copied; a mask function strips anything that
  looks like an API key or password before export. Langfuse data lives in its own
  volumes (`langfuse-*`); `docker compose down -v` removes it.
- **Cloud models need explicit consent** (section 4.3). With them on, datasheet text,
  figure images and diagram crops are sent to the provider; the UI footer shows which
  provider is active. Datasheets under NDA should use the `ollama` provider.
- **AI dev tools never read secrets or uploaded data**: `.cursorignore`,
  `.claude/settings.json` deny rules, and the "Sensitive files" rules in `AGENTS.md`.
- **No auth by default.** Safe only because ports bind to `127.0.0.1`. If you expose it
  on a LAN, add auth first (answer 4).
- Edge cases to test: encrypted PDF, zero-text scanned PDF, 1,000-page PDF, duplicate
  upload, delete during ingestion, table continued across pages, rotated pages
  (landscape tables), embedding model changed after indexing, model server down
  (503 with a clear message, not a stack trace), question with no selected documents,
  Azure 429 rate limits during ingestion (backoff, resume), vision model returning
  empty or non-JSON output for a figure (skip and log), FAISS index file missing or
  from another embedding model (rebuild from Postgres chunks).

## 11. Observability and evaluation

### 11.1 One id for the whole transaction: `app_tid`

```
web (newAppTid)  ── X-App-Tid + traceparent ──►  API middleware (validate or create, bind)
                                                    │  echoed in the X-App-Tid response header
       ┌────────────────────────────────────────────┼──────────────────────────────┐
       ▼                                            ▼                              ▼
 every log line ("app_tid")            Postgres: /* app_tid */ comment;    Langfuse trace id
 every KPI log line                    jobs.app_tid ─► worker re-binds     = app_tid
                                       it for parse/enrich/embed/index     (later: OTel trace id)
```

- One id per **user action** (upload, question, region question), created by the web
  client. It is a W3C trace id (32 lowercase hex), so OpenTelemetry and Langfuse use
  it as the trace id directly; the client sends it both as `X-App-Tid` and inside a
  `traceparent` header.
- The API accepts it only if well formed (otherwise it creates one), binds it in a
  context variable (`shared/telemetry.py`) and returns it in the response header.
  Error messages in the UI show it as "ref …" for bug reports.
- Background work keeps the id: the upload stores it on the `jobs` row, and the worker
  binds it again while it processes that job, so a 3-minute ingestion is one trace.
- Search for one id in the logs, in Postgres (`pg_stat_activity`, `jobs`), in Langfuse
  (it is the trace id) and, after phase 11, in Grafana: the same transaction everywhere.
- The id never goes into **metric labels**: one label value per request would
  explode Prometheus storage. Metrics are aggregates; ids live in logs and traces.

### 11.2 KPIs: one catalog, recorded from day one

The `Telemetry` port (`shared/telemetry.py`, stdlib only, so every layer may use it)
has two calls: `count(kpi, value, **labels)` and `observe(kpi, value, **labels)`. The
helper `measured(telemetry, calls_kpi, duration_kpi, **labels)` wraps any call and
records it once with `outcome` (`success`, `failure` with `error_type`, or a more
specific result) plus its duration.

All KPIs are declared in **`shared/kpis.py`**, with their labels. Exporters reject a
label the KPI does not declare, so names cannot drift and dashboards stay valid.

| Area | KPI (prefix `procurement.`) | Labels | Answers questions like |
|------|-----------------------------|--------|------------------------|
| API | `http.requests`, `http.duration` | route template, method, status class | error rate, slow endpoints |
| Upload | `documents.uploads` | outcome: accepted, duplicate, rejected | how many uploads fail validation |
| Ingestion | `ingestion.stage.runs`, `ingestion.stage.duration`, `ingestion.pages`, `ingestion.elements`, `ingestion.figures`, `jobs` | stage, outcome, ocr, kind, source | which stage fails or is slow; OCR share; figure enrichment failures; retries |
| Models | `model.calls`, `model.duration`, `model.tokens` | provider, role (chat, vision, embedding, scope), outcome, direction | calls and failures per provider, 429s, latency, token use |
| Retrieval | `retrieval.searches`, `retrieval.duration`, `vector_index.ops` | outcome (hit, empty), store, op | empty-result rate, pgvector vs Milvus |
| Assistant | `assistant.questions`, `assistant.duration`, `assistant.scope`, `assistant.tool_calls`, `assistant.citation_gate`, `diagram.questions` | engine, outcome (cited, general, library, not_found, refused, failure), topic, tool, gate result | refusal rate, not-found rate, how often the gate replaces an answer, tools per question |

**Now:** `JsonLogTelemetry` writes each record as a JSON log line
(`"event": "kpi"`, name, value, unit, labels, app_tid). Nothing extra to run, and the
numbers are already there to count. Model KPIs come from a LangChain callback
(`ModelKpiCallback`) on every agent and scope call; ingestion's direct SDK calls use
`measured(...)` with the same KPIs.

**Phase 11 (last):** an `OtelTelemetry` adapter implements the same port with the
OpenTelemetry SDK. Only `bootstrap` changes; the catalog becomes OTel instruments
one to one.

### 11.3 Tracing of model and agent steps (Langfuse, self-hosted)

With `PROCUREMENT_LANGFUSE_ENABLED=true`, `bootstrap/observability.py`
(`TraceCallbacks`) gives each assistant run a Langfuse handler whose **trace id is
the app_tid**. Each question becomes one trace: scope check, every agent step, every
tool call with inputs and sources, every model call with tokens and cost, and the
final gate. With tracing off, the app behaves the same and sends nothing.

### 11.4 Metrics dashboards (Grafana + Prometheus, last phase)

Added only once the app works end to end (build plan phase 11), as the compose
profile `monitoring`: OpenTelemetry Collector (receives OTLP from api and worker),
Prometheus (scrapes the collector), Grafana with provisioned dashboards and alerts
built from the KPI catalog. Optional in the same phase: Loki for logs (search by
app_tid) and Tempo for HTTP/DB spans; Langfuse stays the place for LLM traces, and
the shared trace id links them.

### 11.5 Evaluation

`make eval` reads every `docs/eval/golden-*.yaml`, runs each question
through the assistant against the running stack (one app_tid per question), and
scores it with the pure functions in `backend/src/procurement_app/evaluation/scoring.py`:
answer match, reject hit (wrong units like `0.1 mA`), citation page, citation
documents, retrieval hit, not-found, scope (refused exactly when expected), plus tool
calls and latency. It prints a table per set and, when Langfuse is enabled, also:

1. syncs each set to a Langfuse **dataset** (`procurement-<set>`, item id = question id);
2. runs it as a Langfuse **experiment** (`run_experiment`) named after the provider,
   vector store and engine, e.g. `azure-pgvector-agent`;
3. attaches every score to that question's trace, so a failing answer opens straight
   into the steps that produced it.

Runs to compare in the report: Azure vs Ollama, pgvector vs Milvus, agent vs workflow.
An LLM-as-judge score (faithfulness to the cited sources) can be added later as a
Langfuse evaluator; the deterministic scores stay the gate.

## 12. Decisions log (ADR-lite)

| # | Decision | Alternatives | Reason |
|---|----------|--------------|--------|
| 1 | Hexagonal layout, Protocol ports, constructor injection | Layered MVC; Clean/Onion | Swappable parser/runtime/store, testable with fakes |
| 1b | DDD-lite: 3 bounded contexts, shared kernel, one aggregate | Full tactical DDD; no DDD | Room to add part catalog, sourcing, agents as new contexts; avoid ceremony while rules are thin |
| 2 | Docling for parsing, OCR only on raster regions; OCR engine configurable (RapidOCR default, Azure Document Intelligence for scans) | OCR everything; vision LLM as default OCR; Marker; MinerU | Accuracy on born-digital PDFs, MIT licence, bbox provenance; LLM OCR can invent characters |
| 3 | Chunks in Postgres; `VectorIndex` and `KeywordIndex` as separate ports; RRF fusion in domain | One `ChunkIndex` port tied to Postgres | Any vector store (pgvector default, Milvus, FAISS, Qdrant) plugs in by storing only ids + vectors |
| 3c | Milvus as the phase 7 swap demonstration | FAISS; Qdrant | Real multi-process database with delete-by-filter and BM25; FAISS would need hand-built persistence and reload |
| 9 | Remap Symbol-font glyphs; store revision metadata per document | Trust the text layer; ignore revisions | ESD5581 text layer turns µA into mA and Ω into W; two revisions disagree on VBR and reel size |
| 3b | Structure-aware chunks with context header, prose overlap, table header repetition | One page per chunk; fixed-size windows | Pages mix topics and tables cross pages; context header keeps short table chunks findable |
| 4 | Postgres job table, one worker | Celery + Redis | Fewer moving parts at single-user scale |
| 5 | Azure OpenAI default; one OpenAI-compatible adapter per model port; OpenAI and Ollama by config | Ollama default; one adapter per vendor | Best answer and vision quality without a GPU; DRY; Ollama keeps the offline option |
| 6 | React + pdf.js | HTMX; Streamlit | Viewer with highlights and region select is core |
| 7 | Render crops server-side from original PDF | Browser canvas screenshot | Resolution and fidelity for the VLM |
| 8 | Index figure content from the vision model, tagged approximate; tables win on conflict | Never index chart values; index parser output as-is | Makes figures searchable without letting misread values pass as datasheet facts |
| 10 | One LangGraph tool-calling agent for answering; ingestion stays a fixed pipeline; workflow engine kept as baseline | No agent; multi-agent supervisor; Microsoft Agent Framework; plain tool loop | Explicit graph, streaming and Langfuse tracing built in; room for memory and multi-agent later; a single agent is cheaper and easier to evaluate |
| 11 | Domain restriction in layers: scope guard node, strict prompt, read-only scoped tools, citation gate, scope evals | System prompt only | A prompt alone drifts and can be overridden; each layer is testable on its own |
| 12 | Self-hosted Langfuse (compose add-on file) for traces, datasets and experiments | LangSmith (cloud); Phoenix; logs only | Open source, runs locally, native LangGraph integration, datasets and experiments in the same UI |
| 13 | `Telemetry` port + KPI catalog from phase 0, exported as JSON log lines; OpenTelemetry adapter, Prometheus and Grafana in the last phase | OTel SDK in every module now; add metrics at the end | KPIs exist from the first feature without running a metrics stack; swapping the exporter touches only bootstrap |
| 14 | `app_tid` = W3C trace id, created by the web client, carried through API, jobs, SQL comments and Langfuse; never a metric label | Server-generated request id; separate ids per system | One id finds a whole transaction in every tool; compatible with OTel and Langfuse without mapping |
| 16 | One `.env.example` per app (backend, frontend, db) plus a root file for compose and shared values; each value in exactly one file | One root `.env` for everything | Each app is self-describing and least-privilege (a service sees only its values); shared values cannot drift because they are never copied |
| 17 | Microfrontends as the target frontend architecture; v1 is one modular app with feature folders per business area, no cross-feature imports, shell + event-bus contracts | Microfrontends from day one; plain single app | Keeps v1 simple for one developer while making the later split a move, not a rewrite |
| 15 | Core compose file with only db, api, worker, web; every optional system is an add-on file chosen with `COMPOSE_FILE`; Milvus and monitoring files arrive in the phase that needs them | One file with profiles | Default run starts only what is required; optional secrets (Langfuse) are not needed for the core stack; each phase adds its own file |

## Appendix: open design questions (defaults assumed above)

1. Hardware: GPU model, VRAM, RAM. A GPU now matters only for Ollama or faster Docling.
2. OS. Default Linux or WSL2; macOS runs Ollama natively.
3. Volume and concurrency. Default 1 user, about 200 datasheets, 1 ingestion at a time.
4. Users and auth. Default single user, no login, localhost only.
5. Frontend. Default React + Vite + TypeScript + pdf.js.
6. Model provider. **Decided: Azure OpenAI default**; OpenAI and Ollama by config.
7. Vector store. **Decided: pgvector default, replaceable**; Milvus adapter in phase 7.
8. Quality targets. Default first token under 5 s; eval targets in section 1.
9. GitHub. Default: you create a private repo; nothing is pushed for you.
