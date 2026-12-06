# AGENTS.md

Single source of truth for every AI coding tool in this repo (Cursor, Claude Code,
VS Code Copilot, Codex). Tool-specific files only point here or are generated from
`.ai/`. **Edit this file and `.ai/`, never the generated wrappers.**

## Project

- **procurement-app**: self-hosted app (open-source components) for hardware procurement. v1 scope: ask
  questions about uploaded datasheets (later: part catalog, sourcing, multi-agent assistant; see
  `docs/architecture.md` 3.5). Users upload electronics datasheet PDFs,
  ask questions, and get answers with citations that open the exact page and highlight
  the source box; "diagram mode" asks a vision model about a selected page region.
- Stack: Python 3.12+, FastAPI, Postgres (+ pgvector by default; vector store is
  swappable, e.g. Milvus), Docling (parsing), Azure OpenAI by default with OpenAI and
  Ollama supported through one OpenAI-compatible adapter per model port (LLM,
  VLM, embeddings); LangGraph agent for answering; self-hosted Langfuse for traces and
  evals; React + Vite + TypeScript + react-pdf in `frontend/`. Docker Compose.
- Layout (top level): `frontend/` (React app), `backend/` (Python: `pyproject.toml`,
  `uv.lock`, `Dockerfile`, `src/procurement_app/{shared,library,qa,diagram,bootstrap,evaluation}`,
  `tests/` with `unit/<context>/`, `architecture/`, `fakes.py`), `db/` (`init/` SQL run
  when the volume is created, `migrations/` numbered schema files), `docs/`, `scripts/`,
  compose files at the root. Put new code in the matching folder; never Python outside
  `backend/`, never SQL schema outside `db/migrations/`.
- Dependencies: **uv**, run from `backend/` (`cd backend && uv add <pkg>`; worker-only
  deps go in the `worker` extra). Frontend: `npm --prefix frontend ci`. First-time
  setup: `make setup`; undo: `make unsetup`. Python commands (pytest, ruff, mypy) run
  from `backend/`, e.g. `cd backend && uv run pytest tests/unit/qa -q`.
- Before planning any feature, read `docs/architecture.md` and the matching phase in
  `docs/build-plan.md`. The phase's acceptance criteria are the minimum for the plan. `docs/codebase-guide.md` says what each existing file does.
- Run tests: `make ai-test` · Security: `make ai-security` · Integration (stack up):
  `make test-integration`.

## Architecture rules (hexagonal + DDD-lite; enforced by `backend/tests/architecture/`)

Why and full detail: `docs/architecture.md` section 3. Rules for every change:

- **Bounded contexts** are top-level packages: `library` (documents, lifecycle,
  parsing, indexing), `qa` (the assistant: agent, answers, citations, scope),
  `diagram` (region questions).
  Put code in the context that owns the concept. `shared/kernel.py` holds only
  `BBox`, `Provenance`, `Passage`; add to it only if two contexts exchange the type.
- **Contexts never import each other** (or `bootstrap`). A downstream context
  declares the port it needs; `bootstrap/container.py` passes in the upstream
  context's published use case (`library/application/published.py`).
- **Inside a context (hexagonal):** `domain/` is stdlib + `shared` only, no I/O;
  `application/` holds `ports.py` (`typing.Protocol`) and use cases that receive
  ports via `__init__`; `adapters/inbound/` (routers, worker) only call use cases;
  `adapters/outbound/<tech>/` implements one port per module.
- **Aggregate rules:** change a `Document`'s status only through its methods
  (`start_parsing`, `start_indexing`, `mark_ready`, `mark_failed`, `requeue`);
  repositories `save()` the whole aggregate. Value objects stay immutable and
  self-validating.
- Every new port gets an in-memory fake in `backend/tests/fakes.py` plus a static
  conformance line at the bottom. Unit tests use fakes, not library mocks.
- Bounding boxes are `shared.kernel.BBox`: normalized `[0,1]`, top-left origin.
  Convert from library coordinates inside the adapter, once.
- Values read from figures by the vision model are tagged `ContentSource.VISION_MODEL`
  and presented as approximate; a table value wins over a figure value. Ports are
  synchronous.
- Retrieval storage is three ports: `ChunkRepository` (Postgres, system of record),
  `VectorIndex` (ids + vectors only) and `KeywordIndex`. Never put metadata filtering,
  text or business logic into a vector store adapter; every `VectorIndex` adapter
  must pass the shared contract test.
- Model providers are configuration, not code: never import a vendor SDK outside
  `adapters/outbound/openai_compat/` and `bootstrap/`.
- **Assistant (LangGraph):** LangGraph, LangChain and Langfuse are imported only in
  `qa/adapters/outbound/` and `bootstrap/`. Rules live in framework-free code: scope
  policy (`qa/domain/scope.py`), prompts (`qa/application/prompts.py`), the citation
  gate (`finalize_answer`). Tools are read-only, call other contexts' published use
  cases through qa ports, and are always limited to the user's selected documents.
  Never weaken the scope guard or the citation gate to make an eval pass; fix
  retrieval or the prompt instead. Ingestion stays a fixed pipeline, not an agent.
- Test graph code with `backend/tests/scripted_llm.py` (scripted replies), never a real model.
- **Frontend (target: microfrontends later, docs/architecture.md 4.4):** one folder per
  business area in `frontend/src/features/<area>/` (library, assistant, viewer, ...);
  features never import each other and communicate through routes and the typed
  event bus in `frontend/src/shared/`; `App.tsx` is only the shell; settings only via
  `frontend/src/config.ts`. Do not introduce Module Federation or split packages
  until the build plan says so.
- **Telemetry:** record KPIs only through the injected `Telemetry` port and the
  catalog in `shared/kpis.py` (add the KPI there first); wrap calls with
  `measured(...)`. Never put `app_tid`, ids, filenames or text in metric labels.
  Log with `logging` (JSON, `app_tid` added automatically); never `print`.
- **app_tid:** bound per HTTP request by the middleware and per job by the worker
  (`bind_app_tid`); store it on `jobs` rows; prefix SQL with `sql_comment()`. The web
  client sends it via `apiFetch` only; do not call `fetch` directly in the frontend.
- Do not add domain events, new aggregates or new contexts unless the plan for
  the current feature needs them (KISS); note the idea in the plan instead.

## Sensitive files (all agents, all tools)

- **Never open, print, search or summarize**: any `.env` or `.env.*` file in any folder
  (`.env`, `backend/.env`, `frontend/.env`, `db/.env`; `.env.example` files are fine), `secrets/`, `*.pem`, `*.key`, `data/` (uploaded datasheets and
  database files, which may be under NDA), `backups/`, `backend/tests/fixtures/*.pdf`,
  `.ai/security-raw/`. Do not run `env`, `printenv` or `cat` on them either.
- Need a config value? Read the `.env.example` files and `bootstrap/settings.py`, and
  ask the human for anything else.
- **Env file layout:** one `.env.example` per app (`backend/`, `frontend/`, `db/`) plus
  the root one for compose and values several services share (DB credentials,
  Langfuse keys). A value lives in exactly one file: the app's file if only that app
  uses it, the root file if several do (compose injects it). New backend setting =
  field in `bootstrap/settings.py` + line in `backend/.env.example`. `frontend/.env`
  holds only public `VITE_*` values: never a secret. Never paste a key, token or connection string into code,
  tests, plans, run files or PR text; tests use obviously fake values (`sk-test`).
- Enforced where the tool allows it: `.cursorignore` (Cursor), `.claude/settings.json`
  deny rules (Claude Code). Copilot and Codex rely on this section, so treat it as a
  hard rule. If a task seems to need one of these files, stop and ask.

## Engineering standards (all agents)

- **KISS**: the simplest design that meets the acceptance criteria. No speculative
  abstractions, no frameworks for one call site. Plain functions and dataclasses first.
- **DRY**: reuse existing helpers before writing new ones; extract only on the
  third repetition or when logic must stay in sync.
- **SOLID**, applied pragmatically: one responsibility per module/class; depend on
  small `typing.Protocol` interfaces at boundaries (DB, HTTP clients, clock,
  filesystem); pass dependencies in through constructors or function arguments
  rather than importing globals.
- Python specifics:
  - Type hints on every public function; code passes `mypy` and `ruff`.
  - Validate input at the boundary (e.g. Pydantic models); never trust request data.
  - Raise specific exceptions; never bare `except:` or silently swallow errors.
  - DB access through the ORM or parameterized queries only; never f-string SQL.
  - No `eval`/`exec`, `pickle` on untrusted data, `subprocess(..., shell=True)`,
    or `yaml.load` without `SafeLoader`.
  - Use `secrets` (not `random`) for tokens; set timeouts on every network call.
  - No mutable default arguments; no module-level mutable state.
- Go projects (optional): wrap errors with `%w`, `context.Context` first,
  parameterized SQL, table-driven tests.
- Never commit secrets. Config comes from env vars. Never weaken auth, TLS or
  input validation to make a test pass.
- Keep diffs small and focused on the plan. Unrelated refactors go in a note,
  not in the change.

## AI-native delivery pipeline

Every feature runs through five agents in order. Each writes a handoff file in
`.ai/runs/<run-id>/` so the whole run is auditable and resumable.

| # | Agent | Writes | Gate to continue |
|---|-------|--------|------------------|
| 1 | `planner` | `01-plan.md` | Human approves the plan (or standing approval, rule 3a) |
| 2 | `implementer` | code + `02-implementation.md` | Builds, follows plan |
| 3 | `tester` | tests + `03-test-report.md` | `Verdict: PASS` |
| 4 | `security` | `04-security-report.md` | `Verdict: PASS` (no unaccepted High/Critical) |
| 5 | `pr` | `05-pr.md`, local commits | Human approves push (or standing approval, rule 5) |

Rules for the orchestrator (the main chat that invokes the agents):

1. `run-id` = `YYYYMMDD-<short-kebab-feature>` (e.g. `20261130-user-export`).
   Create the folder and copy templates from `.ai/templates/`.
2. Work on a branch `feat/<short-kebab-feature>`; never on `main`.
3. Stop after the planner and ask the human to approve or edit `01-plan.md`.
   3a. **Standing approval (opt-in).** Only when the human's request says so in
   words (for example "run the pipeline without confirmations", "auto approve",
   "open the PR when it passes"), the orchestrator records
   `Status: APPROVED (standing approval from the human, <date>, request: "<quote>")`
   in `01-plan.md` and continues without asking. It covers the plan gate and
   opening a **draft** PR for that run. It never covers: accepting a High or
   Critical security finding, merging, pushing to `main`, force-pushing, or going
   past the 2-loop limit. Those still stop and ask the human. A request without
   that wording gets the normal gates.
4. If tester or security returns `FAIL`, send the report back to `implementer`
   and re-run that gate. **Max 2 loops per gate**, then stop and ask the human.
5. Never `git push`, open a PR, or merge without explicit human approval in chat.
   Standing approval (rule 3a) is that approval for a draft PR only. Merging
   always needs a human.
6. Each agent reads only the previous handoff files plus the code it needs,
   not the whole chat history.

Codex and any tool without the `/ship-feature` command: when asked to "ship a
feature" or "run the pipeline", follow the table and rules above, delegating to
the custom agents in `.codex/agents/` by name.

## Commands

| Purpose | Command |
|---------|---------|
| Lint, types, tests, coverage | `make ai-test` (wraps `scripts/ai/test.sh`; Python or Go auto-detected) |
| Security scans | `make ai-security` (wraps `scripts/ai/security.sh`) |
| Regenerate agent wrappers | `make ai-sync` |
| Check wrappers are in sync | `make ai-check` |
