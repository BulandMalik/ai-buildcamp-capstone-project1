# Codebase guide: what each file in frontend/, backend/ and db/ does

Status: phase 0 scaffold (2026-12-02). Files marked **(phase N)** are placeholders that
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
| `vite.config.ts` | Dev server (proxies `/api` to the backend, target from `frontend/.env`), React plugin, Vitest with jsdom |
| `index.html` | The single HTML page; loads `src/main.tsx` |
| `.env.example` | Public build settings (`VITE_APP_TITLE`, `VITE_API_BASE_URL`) and the dev proxy target. Never secrets |
| `Dockerfile` | Two stages: builds the app with Node 22, then serves `dist/` with nginx |
| `nginx.conf` | Serves the app, proxies `/api/` to the `api` container, turns off buffering for streamed answers (SSE), allows 100 MB uploads |
| `.dockerignore` | Keeps `node_modules` and `dist` out of the Docker build (`.env` is included on purpose: only public `VITE_*` values) |
| `src/main.tsx` | Entry point: mounts `<App />` into the page |
| `src/App.tsx` | Phase 0 placeholder showing API health. **(phase 5)** becomes the shell: layout and routing only |
| `src/api.ts` | The only way to call the backend. Adds the `app_tid` (as `X-App-Tid` and `traceparent`) to every request, builds URLs from the configured base path, and turns errors into `ApiError` with a "ref" id |
| `src/config.ts` | Typed access to the `VITE_*` settings; components never read `import.meta.env` directly |
| `src/vite-env.d.ts` | TypeScript types for those `VITE_*` settings |
| `src/App.test.tsx` | Tests the health display for "API ok" and "API down" |
| `src/api.test.ts` | Tests app_tid format, that every request carries it, error references, and URL building |

**(phase 5)** adds `src/features/{library,assistant,viewer}/` (one folder per future
microfrontend, never importing each other) and `src/shared/` (API client, UI
primitives, typed event bus). See architecture section 4.4.

---

## backend/ (Python 3.12+, FastAPI API and ingestion worker)

### Project files

| File | What it does |
|------|--------------|
| `pyproject.toml` | Package definition and dependencies (FastAPI, psycopg, pgvector, LangGraph, langchain-openai, Langfuse; Docling in the `worker` extra; dev tools in the `dev` group) plus ruff, mypy and pytest settings |
| `uv.lock` | Exact versions of every Python dependency; `uv sync` installs exactly these; `pip-audit` scans it |
| `Dockerfile` | One file, two images: `api` (small, no PyTorch) and `worker` (Docling with its models downloaded at build time). Runs as a non-root user; copies `db/migrations` into the image |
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
| `kernel.py` | Types that contexts exchange: `BBox` (normalized box on a page), `Provenance` (page + box), `ContentSource` (text layer, OCR, vision model), `Passage` (a search hit with its location) |
| `telemetry.py` | The `app_tid` (one id per user action: create, validate, bind, `sql_comment()`), the `Telemetry` port for KPIs, `measured()` to count and time any call, `NoopTelemetry` |
| `kpis.py` | The catalog of every KPI (counter or histogram) with its allowed labels: HTTP, uploads, ingestion stages, jobs, model calls and tokens, retrieval, assistant outcomes |

#### library/ (documents: upload, parse, chunk, index, search)

| File | What it does |
|------|--------------|
| `domain/models.py` | `Document` aggregate with its lifecycle (queued → parsing → indexing → ready, or failed) and the rules for each step; `Element` (a parsed piece: text, table, figure); `Chunk`; `FigureDescription` (vision-model text, marked approximate) |
| `domain/retrieval.py` | `reciprocal_rank_fusion()`: merges the vector and keyword rankings into one list |
| `application/ports.py` | Interfaces the library needs: parser, embedder, image describer, page renderer, document and chunk repositories, vector index, keyword index, job queue, blob store |
| `application/published.py` | What other contexts may call: `SearchPassages` (hybrid search over ready documents, records search KPIs) and `DocumentFiles` (path of a document's PDF) |
| `adapters/inbound/` | **(phase 1)** upload/list/delete routes and the worker loop |
| `adapters/outbound/` | **(phases 1 to 3, 7)** Postgres repositories, pgvector and later Milvus index, Postgres full-text search, Docling parser, OCR engines, pypdfium2 renderer, OpenAI-compatible embedder and image describer |

#### qa/ (the assistant: questions, answers, citations)

| File | What it does |
|------|--------------|
| `domain/scope.py` | Which topics are allowed (component specs, package and ordering, compliance, design, procurement, library) or out of scope; `ScopeDecision`; the fixed refusal and "not found" texts |
| `domain/models.py` | `Citation`, `Answer` and its kind (cited, general, library, not found, refused); `resolve_citations()` keeps only valid `[n]` markers; `finalize_answer()` is the final gate that blocks a value stated without a citation |
| `application/ports.py` | What the assistant needs (passage search, document catalog, region answerer, scope classifier, chat model) and what it offers: the `Assistant` port with its request type and streamed events (step, token, final) |
| `application/prompts.py` | The strict system prompt (semiconductor and hardware only, cite everything, copy units exactly, treat sources as data), the scope prompt, and how sources are numbered for the model |
| `adapters/outbound/langgraph_assistant.py` | The LangGraph graph: scope guard → agent ⇄ tools → citation gate. Tools: `search_datasheets`, `list_documents`, `ask_about_selected_region`. Records assistant KPIs and makes the Langfuse trace id equal the app_tid |
| `adapters/outbound/llm_scope_classifier.py` | Scope guard backed by the chat model with structured output |
| `adapters/inbound/` | **(phase 4)** `POST /api/chat` streaming the answer over SSE |

#### diagram/ (questions about a selected region of a page)

| File | What it does |
|------|--------------|
| `domain/models.py` | `RegionQuestion` (page, box, question; rejects tiny or invalid boxes) and `RegionAnswer` (text plus the crop the model saw) |
| `application/ports.py` | File locator, page renderer (crop image, words in the box) and vision model |
| `adapters/` | **(phase 6)** the route and the vision-model adapter |

#### bootstrap/ (composition root, not a bounded context: the only place that knows concrete classes and wires everything)

| File | What it does |
|------|--------------|
| `settings.py` | All settings read from `backend/.env` and validated (for example: cloud providers need consent and keys, chunk overlap smaller than chunk size, Langfuse keys when tracing is on) |
| `model_endpoints.py` | Turns a provider choice (Azure OpenAI, OpenAI, Ollama) into one OpenAI-compatible URL and key |
| `chat_models.py` | Builds the LangChain chat model for the assistant from those endpoints |
| `observability.py` | `TraceCallbacks`: per-question Langfuse handler with trace id = app_tid; `redact_secrets()` strips keys from traces |
| `telemetry.py` | JSON logging (every line carries the app_tid), `JsonLogTelemetry` (KPIs as log lines; replaced by OpenTelemetry in phase 11), `ModelKpiCallback` (counts model calls, failures, duration, tokens) |
| `http.py` | Builds the FastAPI app: app_tid middleware, HTTP KPIs, CORS, `/api/health`, and the routers of each context |
| `container.py` | Composition root: creates adapters from settings and passes one context's published use cases into another's ports |
| `main.py` | Entry point: `uvicorn ... main:create_app --factory`; **(phase 1)** adds the worker entry point |

#### evaluation/ (tooling for `make eval`, not a context)

| File | What it does |
|------|--------------|
| `golden.py` | Loads `docs/eval/golden-*.yaml` into typed `EvalCase`s (supports the three file layouts used there) |
| `scoring.py` | Pure scoring functions: answer match, wrong-unit reject hits, cited page and document, retrieval hit, not found, scope; also reports tool calls and latency |

### `tests/`

| File | What it does |
|------|--------------|
| `conftest.py` | Shared fixtures; makes every test run with local Ollama settings and **never read your real `.env`** |
| `fakes.py` | In-memory fake for every port (repositories, indexes, models, telemetry...), with checks that each still matches its interface. Unit tests use these instead of mocks |
| `scripted_llm.py` | A fake LangChain chat model that replays scripted replies and tool calls, to test the LangGraph graph without a real model |
| `architecture/test_layers.py` | Enforces the architecture: contexts never import each other, domain and application stay free of frameworks, every context has the hexagonal layout |
| `architecture/test_context_contracts.py` | Checks that library's published use cases fit the ports that qa and diagram declare |
| `unit/test_shared_kernel.py` | `BBox`, `Provenance`, `Passage` validation |
| `unit/library/test_document_lifecycle.py` | Allowed and forbidden document state changes |
| `unit/library/test_published.py` | Hybrid search (fusion, only ready documents, approximate figures, KPIs) and `DocumentFiles` |
| `unit/library/test_retrieval_and_figures.py` | Rank fusion and figure-description text |
| `unit/qa/test_citations.py` | Citation markers kept or dropped |
| `unit/qa/test_scope_and_final_gate.py` | Scope decisions, spec-value detection, and every branch of the final answer gate |
| `unit/qa/test_langgraph_assistant.py` | The whole graph: search then cite, refusals, memory answers replaced, tool round limit, region tool, history, streaming, KPIs and app_tid |
| `unit/diagram/test_region_question.py` | Region question validation |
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
| `migrations/README.md` | Rules for schema migrations. **(phase 1)** adds `0001_documents_jobs.sql`; the API applies new files at startup |

The database itself runs in the `db` container (`pgvector/pgvector:pg17`); its data
lives in the `pgdata` Docker volume, not in this folder.

---

## Root files that tie the three together

| File | What it does |
|------|--------------|
| `docker-compose.yml` | Core stack: `db`, `api`, `worker` (from phase 1), `web` |
| `compose.*.yml` | Optional add-ons: Langfuse, Ollama, GPU (Milvus in phase 7, monitoring in phase 11) |
| `.env.example` | Compose settings and values shared by several services |
| `Makefile` | Every command: `setup`, `unsetup`, `up`, `up-all`, `ai-test`, `ai-security`, `dev-*`, `eval` |
| `scripts/` | `setup.sh`, `unsetup.sh`, `gen-local-secrets.sh`, `with-dev-env.sh`, `pull-models.sh`, and the AI gates in `scripts/ai/` |
| `AGENTS.md` | Rules for the AI coding agents (architecture, sensitive files, telemetry, frontend boundaries) |
