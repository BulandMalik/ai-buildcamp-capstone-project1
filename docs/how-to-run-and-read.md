# How to run this, and how to read the code

Start here if you cloned the repo and want the app running, or if you want a map
before opening files. Design reasons are in [`architecture.md`](architecture.md).
A file-by-file list is in [`codebase-guide.md`](codebase-guide.md). The build
order is in [`build-plan.md`](build-plan.md).

What is implemented on this branch: upload and background ingestion, search over
the parsed datasheet, a streaming chat with citations, the web UI (library,
chat, PDF viewer), and diagram mode (draw a box on a page and ask a vision
model). Milvus, conversation history, and dashboards are later phases.

## Run it

You need Docker (with Compose running), Node.js 20+, and [uv](https://docs.astral.sh/uv/).
`make setup` checks those and installs the rest.

```bash
make setup
```

Then put your model settings in `backend/.env` (created from
`backend/.env.example`). The default provider is Azure OpenAI:
`PROCUREMENT_AZURE_OPENAI_ENDPOINT`, `PROCUREMENT_AZURE_OPENAI_API_KEY`, and the
deployment names. Do not commit that file.

```bash
make up
open http://127.0.0.1:8080
```

`make up` starts four containers from `docker-compose.yml`:

| Container | Role |
|-----------|------|
| `db` | Postgres with pgvector. No published port. |
| `api` | FastAPI. Applies `db/migrations/` on startup. |
| `worker` | Parses and indexes uploaded PDFs. Without it, documents stay `queued`. |
| `web` | The React app, the only published port (`127.0.0.1:8080`). |

In the UI: drop a PDF in the sidebar, wait until its timeline says ready, tick
it, ask a question. A citation opens that page and draws the source box. The
diagram toggle lets you drag a region and ask about the figure.

Useful commands (full list is the `Makefile`):

```bash
make logs          # follow container logs
make down          # stop; volumes (database and uploads) stay
make ai-test       # ruff, mypy, pytest, frontend typecheck and tests
make ai-security   # secret scan, bandit, dependency audits, semgrep
make eval          # golden questions against a running API
```

`make up-all` also starts Langfuse (traces at http://127.0.0.1:3000). Set
`PROCUREMENT_LANGFUSE_ENABLED=true` in `backend/.env` if you want traces sent.

### Run the processes yourself (reload)

```bash
make dev-db     # Postgres only, on 127.0.0.1:5432
make dev-api    # API with reload on :8000 (from the repo root)
make dev-web    # Vite on :5173; proxies /api to :8000
```

The worker is not started by those three. From `backend/`, after `uv sync --extra worker`:

```bash
uv run --extra worker python -m procurement_app.bootstrap.worker
```

Uploads will sit at `queued` until that process is running and a model key is set.

### If something does not move

- Document stuck on `queued`: the worker is not running, or it cannot reach the model.
- Chat returns a provider error: check `backend/.env` and that
  `PROCUREMENT_ALLOW_EXTERNAL_MODELS=true` when the provider is Azure or OpenAI.
- Empty UI with no API: `make logs`, then `curl -s http://127.0.0.1:8080/api/health`.
- You changed schema SQL: new files belong in `db/migrations/` and run on the next
  API or worker start. Editing an already-applied file does nothing.

`make unsetup` removes the virtualenv, `node_modules`, and build output. It keeps
your database and `.env` files unless you pass `ARGS=--volumes` or `ARGS=--env`.

## Read the code

Read in this order. Each step is one sitting, not the whole tree.

1. **What a click does.** [`frontend/src/App.tsx`](../frontend/src/App.tsx) is only
   the shell: header, three panels, and an event bus. The panels do not import
   each other. A citation click is an event (`citation:open`) that the viewer
   listens for. The bus is [`frontend/src/shared/events.tsx`](../frontend/src/shared/events.tsx).
   Every HTTP call goes through [`frontend/src/shared/api.ts`](../frontend/src/shared/api.ts)
   (`apiFetch`), which adds the request id (`X-App-Tid`).

2. **One screen.** Pick the feature you care about under `frontend/src/features/`:
   - `library/` — upload, the ingestion timeline, delete, retry
   - `assistant/` — streamed chat and citation chips
   - `viewer/` — the PDF page, highlight boxes, diagram selection

3. **Where the backend is wired.** [`backend/src/procurement_app/bootstrap/container.py`](../backend/src/procurement_app/bootstrap/container.py)
   builds the real database and model clients and hands them to the use cases.
   [`bootstrap/main.py`](../backend/src/procurement_app/bootstrap/main.py) is the
   API process. [`bootstrap/worker.py`](../backend/src/procurement_app/bootstrap/worker.py)
   is the ingestion process. Settings are [`bootstrap/settings.py`](../backend/src/procurement_app/bootstrap/settings.py),
   one field per `PROCUREMENT_*` line in `backend/.env.example`.

4. **One request, outside in.** Python is split into three areas that do not
   import each other: `library` (documents), `qa` (the assistant), `diagram`
   (region questions). Inside each area the folders mean:

   | Folder | What belongs there |
   |--------|--------------------|
   | `domain/` | Rules and data. No database, no HTTP, no model SDK. |
   | `application/` | Use cases. They take interfaces (`ports.py`) in the constructor. |
   | `adapters/inbound/` | HTTP routes and the worker loop. They only call use cases. |
   | `adapters/outbound/` | Postgres, Docling, the model client, the PDF renderer. |

   Upload: `library/adapters/inbound/http.py` → `application/documents.py`
   (`UploadDocument`) → `domain/models.py` (`Document`).
   Ingestion: `bootstrap/worker.py` → `library/application/ingestion.py`.
   A question: `qa/adapters/inbound/chat.py` (`POST /api/chat`) →
   `qa/adapters/outbound/langgraph_assistant.py`.
   A diagram box: `diagram/adapters/inbound/http.py` →
   `diagram/application/ask_region.py`.

5. **Why a search hit can highlight a box.** A chunk keeps the page and the
   normalized box (`shared/kernel.py`, `BBox`, values from 0 to 1, origin at the
   top left). The chat `final` event sends those boxes. The viewer draws them as
   percentages of the page, so zoom does not move them
   (`frontend/src/features/viewer/geometry.ts`).

6. **Tests tell you the contract.** Backend unit tests use in-memory fakes in
   [`backend/tests/fakes.py`](../backend/tests/fakes.py), not a database.
   `backend/tests/architecture/` fails the build if a context imports another
   context. `frontend/src/architecture.test.ts` fails the build if one feature
   folder imports another. Run both with `make ai-test`.

When you need a single file and do not know its name, search
[`codebase-guide.md`](codebase-guide.md). When you need to know why a boundary
exists, read [`architecture.md`](architecture.md) section 3, then section 4.4
for the frontend split.

### Things that are easy to miss

- Contexts never import each other. `qa` reaches documents through a port that
  `bootstrap/container.py` fills with a library use case.
- A document's status changes only through methods on `Document`
  (`start_parsing`, `start_indexing`, `mark_ready`, `mark_failed`, `requeue`).
- Vendor SDKs (OpenAI, LangChain, Langfuse) are imported only under
  `adapters/outbound/` and `bootstrap/`.
- Do not open `.env` files, `data/`, or `backend/tests/fixtures/*.pdf` in an AI
  tool. Those hold keys and datasheets. Examples live in the `*.env.example` files.
- Schema changes are new numbered files in `db/migrations/`, not edits to an
  applied file.
