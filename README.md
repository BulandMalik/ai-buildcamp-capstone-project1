# procurement-app

Self-hosted assistant for hardware procurement, built from open-source components. **v1: ask questions about your datasheets.**

Upload electronics datasheets (PDF), ask questions, get answers with citations that
open the exact page and highlight the source. Diagram mode lets you draw a box around
a figure or table and ask a vision model about it. The app runs in local
containers; models come from Azure OpenAI by default, or OpenAI or Ollama.

If this project is useful to you, please give it a star on
[GitHub](https://github.com/BulandMalik/ai-buildcamp-capstone-project1). It helps other
engineers find the project.

- **Run it and read the code:** [`docs/how-to-run-and-read.md`](docs/how-to-run-and-read.md)
- Design: [`docs/architecture.md`](docs/architecture.md)
- Build plan (one `/ship-feature` per phase): [`docs/build-plan.md`](docs/build-plan.md)
- What each file does: [`docs/codebase-guide.md`](docs/codebase-guide.md)
- AI dev pipeline: [`AI-PIPELINE.md`](AI-PIPELINE.md) and [`AGENTS.md`](AGENTS.md)

Status: upload, ingestion, retrieval, streaming chat with citations, the web UI,
and diagram mode are in the tree. Milvus, conversation history, and dashboards
are later phases. See [`docs/how-to-run-and-read.md`](docs/how-to-run-and-read.md).

## Quick start (default: Azure OpenAI)

```bash
make setup              # checks/installs tools, installs deps, creates the env files, runs the gates
# edit backend/.env yourself: PROCUREMENT_AZURE_OPENAI_ENDPOINT, _API_KEY and deployment names
make up                 # core stack only: Postgres + pgvector, API, web
open http://127.0.0.1:8080            # UI; API health at /api/health
```

Add-ons are separate compose files, listed in `COMPOSE_FILE` in the root `.env`:
`compose.observability.yml` (Langfuse, UI at http://127.0.0.1:3000),
`compose.ollama.yml` (local models), `compose.gpu.yml` / `compose.ollama-gpu.yml`
(NVIDIA GPU). `make up-all` starts the core stack, the worker and Langfuse together;
to send traces, also set `PROCUREMENT_LANGFUSE_ENABLED=true`.

### What `make setup` does

Runs `scripts/setup.sh` (macOS, Linux, Windows via WSL2). Safe to run again.

1. **Checks** git, Docker with Compose (and that it is running), Node.js 20+ and uv;
   offers to install uv; uses uv to get Python 3.12+ if needed.
2. **Security tools**: installs gitleaks (pinned version, checksum verified, into
   `~/.local/bin`, or Homebrew on macOS) and semgrep (as a uv tool); checks that the
   GitHub CLI is logged in for the PR agent.
3. **Dependencies**: `backend/.venv` (`uv sync`) and `frontend/node_modules` (`npm ci`).
4. **Configuration**: creates `.env` from `.env.example` and fills local passwords and
   Langfuse keys (never printed); reminds you to add the Azure OpenAI values yourself;
   offers `git init` with a first commit; regenerates agent files if out of date.
5. **Verification**: `make ai-test` and `make ai-security`.

Options: `make setup ARGS=--check` (report only, installs nothing),
`ARGS=--yes` (no questions), `ARGS=--skip-verify`. Docker and Node.js are not
installed by the script: they need system installers, so it tells you where to get them.
Setup records what it installed in `.setup-state`, so `make unsetup` removes only that.

### Undo: `make unsetup`

By default it stops the stack and removes `backend/.venv`, `frontend/node_modules`,
caches and build output; your data, env files and tools are kept. Add `ARGS=` with
`--volumes` (delete database, uploads, Langfuse data), `--images`, `--env`, `--tools`
(only tools setup installed), or `--all`; `--dry-run` shows what would happen. It never
touches your code, the git repository, Docker or Node.js.

## Configuration files

| File | For | Notes |
|------|-----|-------|
| `.env` | docker compose and values shared by several services (DB credentials, Langfuse) | `COMPOSE_FILE` picks the add-ons |
| `backend/.env` | API and worker settings (`PROCUREMENT_*`): models, keys, retrieval, ingestion | put your Azure OpenAI values here |
| `frontend/.env` | public `VITE_*` build settings | never secrets: they end up in the browser |
| `db/.env` | Postgres server options | credentials stay in the root `.env` |

Each has a committed `.env.example`; `make setup` creates the real files, which are
git-ignored and blocked for AI tools. See `docs/architecture.md` section 9.

## Assistant and observability

Questions are answered by one LangGraph agent: a scope guard (semiconductor and
electronic-hardware questions only), a tool-calling agent over the selected datasheets,
and a citation gate that blocks uncited values. Every run is traced in the local
Langfuse, and `make eval` records the golden sets as Langfuse experiments. See
`docs/architecture.md` sections 3.7 and 11.

In Azure, deploy a vision-capable GPT "mini" model (named `chat` by default) and
`text-embedding-3-small` (named `embedding`). The app sends datasheet text and figure
images to your Azure OpenAI resource; use the Ollama option for NDA datasheets.

## Other model providers

All three use the same code; only `backend/.env` changes (see the commented blocks in
`backend/.env.example` and `docs/architecture.md` section 4.3):

- **OpenAI** (or vLLM / llama.cpp / LM Studio via `PROCUREMENT_OPENAI_BASE_URL`).
- **Ollama, fully offline:** set the provider lines to `ollama`,
  add `compose.ollama.yml` (and `compose.ollama-gpu.yml` with a GPU) to `COMPOSE_FILE`, then `make up` and
  `make pull-models`. On macOS run Ollama natively instead and point
  `PROCUREMENT_OLLAMA_BASE_URL` at `http://host.docker.internal:11434`.

You can mix them, for example answers from Azure with embeddings from Ollama.

## Vector store

`PROCUREMENT_VECTOR_STORE=pgvector` (default) or `milvus` (build-plan phase 7, which
adds `compose.milvus.yml`). The
vector store only holds ids and vectors behind the `VectorIndex` port, so other stores
(FAISS, Qdrant, Chroma, Azure AI Search) need one adapter and no other changes.

## Local development

```
frontend/   React + Vite + TypeScript UI (nginx image)
backend/    Python API + worker: pyproject.toml, uv.lock, Dockerfile, src/, tests/
db/         init/ (extensions, run once) and migrations/ (numbered SQL)
docs/       architecture, build plan, eval sets
scripts/    setup, unsetup, secrets, AI gates
```

```bash
make setup                            # once: tools, backend/.venv, frontend/node_modules, env files
make dev-db                           # only Postgres in Docker
make dev-api                          # FastAPI with reload on :8000
make dev-web                          # Vite on :5173 (proxies /api to :8000)
make ai-test                          # ruff, mypy, pytest + coverage, frontend checks
make ai-security                      # gitleaks, bandit, pip-audit (from backend/uv.lock), semgrep, npm audit
make unsetup                          # undo setup (ARGS=--all also deletes volumes, env files, tools)
```

## Building features

In Cursor agent chat, run the next phase from `docs/build-plan.md`, for example:

```
/ship-feature Phase 1 from docs/build-plan.md: PDF upload, document registry, blob storage, Postgres job queue and worker skeleton
```

The pipeline stops for your approval after planning and again before any push.

## License

This project is licensed under the MIT License. See [`LICENSE`](LICENSE) for the full
text. You may use, copy, modify, and distribute it, including in commercial projects,
as long as the copyright notice and license are kept.

If you find it helpful, please give the repository a star on GitHub and share it with
your team. Thank you!
