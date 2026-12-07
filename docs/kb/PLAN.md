# KB outline: procurement-app

Written 2026-12-06 against commit `2846145` (branch `claude/html-knowledge-base-eabc2c`).
Output folder: `docs/kb/` (as requested, instead of `kb/` at the root).

## System summary

procurement-app is a self-hosted, single-user web app for hardware engineers and buyers:
they upload electronics datasheet PDFs, ask questions in plain language and get answers
whose every value carries a citation that opens the exact PDF page with the source box
highlighted. A Postgres-backed worker parses each PDF with Docling (in a child process),
chunks it by structure, embeds it and indexes it for hybrid (vector + keyword) search.
A LangGraph agent with a scope guard and a citation gate answers over Server-Sent Events,
and "diagram mode" asks a vision model about a selected page region. It is a Python 3.12
FastAPI modular monolith (hexagonal + DDD-lite, three bounded contexts), a React/Vite
frontend, Postgres 17 + pgvector, and an OpenAI-compatible model layer (Azure OpenAI by
default, OpenAI or Ollama by configuration). It is built by an AI-native pipeline of five
sub-agents (planner, implementer, tester, security, pr) with human gates.

## Pages (in writing order; nav order puts index first)

| # | File | Title | Scope |
|---|------|-------|-------|
| - | `assets/kb.css`, `assets/kb.js` | Shared assets | Layout, components, nav list, TOC, pager, theme, Mermaid |
| 0 | `00-ai-native-workflow.html` | 0 · AI-native development | Sub-agents, `/ship-feature` pipeline, skills, gates, single source of truth, harness controls (requested extra, placed first) |
| 1 | `01-big-picture.html` | 1 · Big picture | Purpose, actors, context diagram, every endpoint/trigger, key numbers |
| 2 | `02-architecture.html` | 2 · Architecture | Stack + every library (version, role, where used), component diagram, modules, stores, config, topology |
| 3 | `03-design-patterns.html` | 3 · Design & patterns | Hexagon + ports, request/job flows, transactions, retries, idempotency, error model, logging/app_tid, conventions |
| 4.1 | `04-01-document-upload.html` | Document upload | `POST /api/documents` |
| 4.2 | `04-02-parsing-elements.html` | Parsing & elements | Worker claim, Docling child process, cleaning rules, `elements`, `GET .../elements` |
| 4.3 | `04-03-chunk-embed-index.html` | Chunk, embed, index | Indexing steps, chunks, vectors, keyword tokens, ready |
| 4.4 | `04-04-document-lifecycle.html` | Document lifecycle | List/get/status polling, file, retry, delete, abandoned jobs |
| 4.5 | `04-05-hybrid-search.html` | Hybrid search | `SearchPassages`, RRF, pgvector + full text |
| 4.6 | `04-06-assistant-chat.html` | Assistant chat | `POST /api/chat`, LangGraph + workflow engines, scope guard, citation gate, SSE |
| 4.7 | `04-07-diagram-mode.html` | Diagram mode | `POST /api/documents/{id}/regions/ask`, region tool |
| 4.8 | `04-08-web-ui.html` | Web UI | React features, event bus, apiFetch, viewer, nginx |
| 4.9 | `04-09-observability-evals.html` | Observability & evals | app_tid, KPIs, JSON logs, Langfuse, `make eval` |
| 5 | `05-playbook.html` | 5 · Playbook | Adding a hexagonal slice (endpoint, adapter, tool, migration, KPI, UI feature) |
| 6 | `06-build-test-run-deploy.html` | 6 · Build, test, run, deploy | Real test results, verified local loop, troubleshooting, deploy, secrets, recovery |
| 7 | `07-gap-register.html` | 7 · Gap register | S/C/P/M gaps ranked, fix-first |
| 8 | `08-reference.html` | 8 · Reference | Routes, every error/exception, settings, env, tables, KPIs, glossary, sources |
| - | `index.html` | Index | Summary, cards, quick reference, "I want to…", KB status |
| - | `samples/` | Samples | `make_sample_datasheet.py` (synthetic PDF), `smoke.sh` (curl loop) |

## Features (data-flow order)

| Page | Inputs / triggers | Entry | Stores |
|------|-------------------|-------|--------|
| 4.1 Upload | `POST /api/documents` (multipart) | `library_router.upload_document` → `UploadDocument.execute` | blob `documents/<id>.pdf`; `documents` insert; `jobs` insert |
| 4.2 Parsing | `jobs` row claimed by worker poll; `GET /api/documents/{id}/elements` | `run_worker` → `ProcessNextJob.run_once` → `IsolatedParser.parse` (child `parse_child`) | `jobs` update; `documents` status/progress/metadata; `elements` replace |
| 4.3 Indexing | continuation of the same job | `ProcessNextJob._index` → `chunk_elements`, `OpenAICompatEmbedder`, `PgChunkRepository.replace`, `PgVectorIndex.upsert` | `chunks` replace (+ generated `tsv`); `chunk_vectors` replace; `documents` step → ready |
| 4.4 Lifecycle | `GET /api/documents`, `GET /{id}`, `GET /{id}/file`, `POST /{id}/retry`, `DELETE /{id}`; abandoned-job sweep | `ListDocuments`, `GetDocument`, `GetDocumentFile`, `RetryDocument`, `DeleteDocument`, `PgJobQueue.fail_abandoned` | `documents`, `jobs` (insert on retry), cascade deletes, blob delete |
| 4.5 Search | agent tool `search_datasheets`, workflow retrieval | `SearchPassages.search` | reads `documents`, `chunk_vectors`, `chunks` |
| 4.6 Chat | `POST /api/chat` (SSE) | `chat_router.chat` → `Assistant.stream` (`LangGraphAssistant` or `WorkflowAssistant`) | read-only (via search/catalog); model provider |
| 4.7 Diagram | `POST /api/documents/{id}/regions/ask`; agent tool `ask_about_selected_region` | `diagram_router.ask` → `AskAboutRegion.execute` | read-only: `documents`, blob; vision model |
| 4.8 Web UI | browser actions | `frontend/src/App.tsx`, `features/*`, `shared/api.ts` | none (calls API) |
| 4.9 Observability | every request/job/model call; `make eval` | `app_tid_and_kpis` middleware, `JsonLogTelemetry`, `TraceCallbacks`, `evaluation.runner` | logs; Langfuse (optional) |

Grouping rule: one page per business capability; endpoints sharing a flow and tables are on
the same page (e.g. list/get/file/retry/delete all manage the `documents` lifecycle).
Parsing and indexing are one job but split into two pages because each has its own
tables, rules and failure modes.

## Unit of extension and exemplars

"Adding functionality" here means adding a **hexagonal slice**: a use case in a context's
`application/`, the ports it needs (`ports.py` Protocols), outbound adapters, an inbound
adapter (router/tool), wiring in `bootstrap/container.py`, an in-memory fake + conformance
line in `backend/tests/fakes.py`, KPIs in `shared/kpis.py`, and tests.

| Kind | Simplest exemplar | Most complete exemplar |
|------|-------------------|------------------------|
| New HTTP endpoint | `RetryDocument` + `POST /documents/{id}/retry` | `UploadDocument` + `POST /documents` |
| New outbound adapter for a port | `PgKeywordIndex` | `PgVectorIndex` + `tests/vector_index_contract.py` |
| New assistant tool | `list_documents` | `ask_about_selected_region` (cross-context via published use case) |
| New schema change | `db/migrations/0002_parsing.sql` | `0003_chunks_vectors.sql` |
| New UI feature | `features/library` | `features/viewer` |

## Open questions

1. Is `figure_enrichment` (vision descriptions of figures, build-plan phase 2b) intended to
   be live? The setting defaults to `true` but no adapter or call site exists.
2. Phase 7 (Milvus) has a DRAFT plan and a local branch but no code on this branch; which
   branch is the source of truth?
3. Is multi-user / LAN exposure planned? The org-level requirement of tenant isolation is
   not met by design (single user, no auth).
4. Real-model behaviour (scope guard accuracy, eval scores) could not be verified: no model
   provider was available in this session, and the private datasheet fixtures are blocked.
5. Docling parsing could not be run locally (the `worker` extra and model files are not
   installed); the real-parser path is from code reading plus the unit tests.
