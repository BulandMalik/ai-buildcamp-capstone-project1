# Capstone scorecard: what the project does for each criterion

Status as of 6 Dec 2026, for the Capstone Project Attempt 2 (due 7 Dec). Scores are a
self-assessment against the course rubric, not an official grade. Each section lists what
the project does, where the evidence is, the estimated score, and the gap to the next point.

## Summary

| # | Criterion | Max | Est. now | Biggest gap |
|---|-----------|----:|---------:|-------------|
| 1 | Problem description | 2 | 2 | README status line is stale (says "phase 0 scaffold") |
| 2 | Knowledge base and retrieval | 2 | 1 | No recorded comparison of dense vs keyword vs hybrid search |
| 3 | Agents and LLM | 3 | 3 | None |
| 4 | Code organization | 2 | 2 | None |
| 5 | Testing | 2 | 1 | No judge tests (the LLM judge is only a draft plan) |
| 6 | Evaluation | 3 | 2 | Scores are rule-based, not LLM-based; no recorded live run |
| 7 | Monitoring | 2 | 1 | No log dashboard (Grafana is build-plan phase 11, not built) |
| 8 | Reproducibility | 2 | 1 | Needs Azure OpenAI keys (or Ollama); eval PDFs are git-ignored |
| | **Base total** | **18** | **13** | |

| # | Bonus item | Max | Est. now |
|---|------------|----:|---------:|
| B1 | Hand-crafted ground truth, documented | 2 | 2 (confirm you wrote the golden sets) |
| B2 | Manual evaluation against the ground truth | 2 | 0 |
| B3 | User feedback collected and documented | 1 | 0 |
| B4 | Logs turned into a ground-truth dataset and evaluated | 2 | 0 |
| B5 | Containerization (Docker for all dependencies) | 1 | 1 |
| B6 | `docker-compose up` starts the whole system | 2 | 2 |
| B7 | Makefile | 1 | 1 |
| B8 | uv for dependencies and virtualenv | 1 | 1 |
| B9 | CI/CD for tests and checks | 2 | 2 |
| B10 | UI for the agent (web) | 1 | 1 |
| B11 | Deployed to the cloud | 2 | 0 |
| | **Bonus total** | **17** | **10** |

**Estimated total: 23 of 35** (21 if B1 is not confirmed). The biggest single lever is a
recorded live `make eval` run plus a manual review of its answers (B2 and criterion 6), and
that run is blocked on one Azure setting (see "Blocker" below).

## Blocker: no live evaluation run yet

The phase 4 verification guide ([`docs/verify/phase-4.md`](verify/phase-4.md)) records that
the chat deployment name in `backend/.env` did not exist on the Azure resource, so every
answer failed with a model 404. The happy path, `make eval` as a live run, and the
per-set numbers have not been recorded anywhere in the repo. Until they are, the
evaluation, retrieval and manual-evaluation points rest on unit tests only.

Two known issues will also show up in the eval:

- Symbol-font units: the parser reads `µA` as `mA` and `Ω` as `W` in some datasheets
  (see [`docs/verify/phase-3.md`](verify/phase-3.md), Known issue 1). The
  `esd-ir-units` question in `docs/eval/golden-esd5581.yaml` is designed to catch exactly this.
- The `sit7101` golden set is skipped because `sit7101.pdf` is not in the repo.

---

## 1. Problem description (2 of 2)

**What we do.** `README.md` opens with the problem: hardware procurement teams upload
electronics datasheets (PDF), ask questions, and get answers with citations that open the
exact page and highlight the source box. Diagram mode lets a user draw a box around a
figure or table and ask a vision model about it. The app runs in local containers.

**Evidence.** The first paragraph and the "Assistant and observability" section of `README.md`.
The full design rationale is in [`docs/architecture.md`](architecture.md) section 1.

**Fix before submitting.** The README still says `Status: **phase 0 scaffold**. Only /api/health works`,
which is wrong. Replace it with the current status (assistant, citations, viewer and diagram mode
are built). A stale status line is the first thing a grader reads.

## 2. Knowledge base and retrieval (1 of 2)

**What we do.**

- Knowledge base: uploaded datasheets are parsed with Docling into elements with page and
  bounding-box provenance, split by a structure-aware chunker (`library/domain/chunking.py`),
  embedded, and stored in Postgres with pgvector (`db/migrations/0003_chunks_vectors.sql`).
- Keyword index: the same chunks are indexed in Postgres full-text search using the `simple`
  configuration, so part numbers, units and symbols are kept as written.
- Hybrid retrieval: the dense (vector) and keyword rankings are fused with Reciprocal Rank
  Fusion (`library/domain/retrieval.py`, `k = 60`) in `library/application/published.py`.
- Filtering: retrieval only searches the documents the user selected and that are `ready`.
- Documentation: `docs/architecture.md` sections 4.2 and 5.4 describe the design; the
  ports (`ChunkRepository`, `VectorIndex`, `KeywordIndex`) are documented in section 3.

**Evaluation evidence.** The golden sets measure retrieval hit (an expected page was among the
retrieved sources) and citation page accuracy (`evaluation/scoring.py`). These are the right
measurements, but no numbers are recorded yet.

**Gap to 2 points.** The rubric wants "the best performing search approach is used", and that
needs evidence. Today the hybrid approach is chosen by design, not by measurement.

- Run `make eval` three times: vector only, keyword only, and hybrid. That needs a small
  setting (for example `PROCUREMENT_SEARCH_MODE`) that skips one ranking in
  `published.py`, which is a small change.
- Record the table in `docs/verify/` and state which approach won and why.
- Known weak spot to mention honestly: the keyword index misses some units (the symbol-font
  issue above).

## 3. Agents and LLM (3 of 3)

**What we do.** One LangGraph agent (`qa/adapters/outbound/langgraph_assistant.py`) with a
scope guard, a tool-calling agent, and a citation gate (`finalize_answer`). It is the default
engine (`PROCUREMENT_QA_ENGINE=agent`). A fixed retrieve-then-answer workflow
(`qa/application/workflow.py`) is kept as the baseline for comparison.

Tools, all read-only and limited to the user's selected documents:

| Tool | Purpose |
|------|---------|
| `search_datasheets(query)` | Hybrid search over the selected datasheets |
| `list_documents()` | Title, revision and page count of the selected datasheets |
| `ask_about_selected_region(question)` | Vision model on the box the user drew (diagram mode only) |

**Evidence.** The tool table and graph description in `docs/architecture.md` section 3.7.
Tests use a scripted model (`backend/tests/scripted_llm.py`), never a real model.

**Why 3 points.** The rubric's top level is "multiple tools, documented". This matches it.

## 4. Code organization (2 of 2)

**What we do.** A Python project in `backend/` (`pyproject.toml`, `uv.lock`, `src/procurement_app/`)
split into bounded contexts (`library`, `qa`, `diagram`) with a hexagonal layout inside each
(`domain/`, `application/`, `adapters/inbound/`, `adapters/outbound/<tech>/`). Architecture
tests in `backend/tests/architecture/` enforce the import rules. A React app is in `frontend/`
and is organized by feature (`assistant`, `library`, `viewer`).

**Evidence.** [`docs/codebase-guide.md`](codebase-guide.md) says what each file does;
[`docs/architecture.md`](architecture.md) section 3 explains the structure and why.

## 5. Testing (1 of 2)

**What we do.**

- Unit tests: `backend/tests/unit/` with fakes (`tests/fakes.py`) and a scripted LLM. The
  last recorded run (phase 6) had 700 unit tests passing with about 91% coverage (gate 80%).
- Architecture tests: `backend/tests/architecture/` check the context and layer rules.
- Integration tests: `backend/tests/integration/` need the stack and run with
  `make test-integration`.
- Real Docling tests: `backend/tests/docling/` run with `make test-parser` (slow, needs model files).
- Frontend tests: Vitest (`frontend/src/**/*.test.tsx`), run by `make ai-test`.
- One command runs lint, types, tests and the coverage gate: `make ai-test`
  (`scripts/ai/test.sh`).

**Gap to 2 points.** The rubric wants judge tests as well: tests where an LLM grades the
output. None exist yet. The only LLM-judge material is the draft plan in
`.ai/runs/20261206-eval-llm-judge/01-plan.md`, which is not implemented and needs a human
decision to start. Implementing it would add judge tests and an LLM-based evaluation column
(see the evaluation section). It is a medium-sized change, so only do it if there is time.

## 6. Evaluation (2 of 3)

**What we do.**

- Ground truth: five hand-written golden sets in `docs/eval/`:
  - `golden-sit7101.yaml`: a single OCXO datasheet (tables across pages, ordering code).
  - `golden-pds3200.yaml`: a Schottky rectifier (merged cells, footnote-dependent values).
  - `golden-esd5581.yaml`: two revisions of one datasheet (symbol-font units, revision differences).
  - `golden-cross-document.yaml`: questions across several datasheets, to check that documents are not mixed up.
  - `golden-scope.yaml`: off-topic and prompt-injection questions that must be refused.
  Each question says what it tests and where the expected page is.
- Runner: `make eval` (`backend/src/procurement_app/evaluation/runner.py`) asks every question
  against the running API, then scores it with `evaluation/scoring.py`:
  - retrieval hit, citation page, citation documents
  - answer match (expected facts present) and reject hit (known-wrong values such as `0.1 mA` absent)
  - not-found accuracy and scope accuracy
  - tool calls and latency
- Targets are written in the runner: 90% retrieval, 90% page, 80% answer match, 100% scope, 0 reject hits.
- Langfuse: with `PROCUREMENT_LANGFUSE_ENABLED=true`, each set is synced to a Langfuse dataset,
  recorded as an experiment, and every score is attached to that question's trace.
- How to run it is documented in [`docs/eval/README.md`](eval/README.md) and the `Makefile`.

**Why 2 points and not 3.**

- The scores are deterministic string and page checks, not LLM-based. Under a strict reading
  of the rubric ("LLM-based evaluation"), this scores 0 until the judge exists.
- The rubric's 3-point level needs the evaluation used to tune prompt, chunking or model,
  documented. Nothing is tuned or recorded yet.

**Gap to 3 points.**

1. Fix the chat deployment name in `backend/.env` (the human must do this; it needs the
   Azure portal), then run `make eval` live and save the table to `docs/verify/eval-results.md`.
2. Record one tuning change with numbers before and after (for example, `PROCUREMENT_QA_ENGINE`
   `workflow` vs `agent`, or vector vs hybrid). The engine switch already exists, so this is
   the cheapest tuning story.
3. Implement the LLM judge (draft plan in `.ai/runs/20261206-eval-llm-judge/01-plan.md`) if time
   allows. It makes the evaluation LLM-based as well as ground-truth based.

## 7. Monitoring (1 of 2)

**What we do.**

- Logs: every log line is JSON and carries an `app_tid` (one id per user action, bound per
  request and per worker job). Shared in `shared/telemetry.py`, bound in `bootstrap/`.
- KPI catalog: every counter and histogram is declared once in `shared/kpis.py` (HTTP,
  ingestion stages, model calls and tokens, retrieval, assistant questions, scope decisions,
  citation gate results, tool calls). Labels are checked, so names cannot drift.
- Tracing: `compose.observability.yml` adds a self-hosted Langfuse. Each question becomes one
  trace whose id is the `app_tid`, with the scope check, agent steps, tool calls, model calls
  with tokens, and the final citation gate. The UI is at http://localhost:3000.
- Documented in `docs/architecture.md` section 11.

**Why 1 point and not 2.** The rubric's 2-point level is "logs collected and displayed in a
monitoring dashboard, process described in README". The logs are collected (JSON to stdout)
but nothing displays them as a dashboard. The Langfuse UI is a trace dashboard for LLM calls,
which is arguably close enough for 2, but that is a judgment call for the grader.

**Gap to 2 points (cheapest options).**

- Add a README section "Monitoring" that says how to open Langfuse, how to find a trace by
  `app_tid`, and how a log line reaches it. This makes the Langfuse case explicit.
- The full answer (Grafana and Prometheus from the KPI catalog) is build-plan phase 11 in
  `docs/build-plan.md`. It is not worth doing before tomorrow.

## 8. Reproducibility (1 of 2)

**What we do.**

- One-time setup: `make setup` checks tools, installs dependencies with uv and npm, creates the
  env files and runs the gates (`scripts/setup.sh`). Undo with `make unsetup`.
- Run: `make up` starts Postgres with pgvector, the API, the worker and the web UI. Dev mode:
  `make dev-db`, `make dev-api`, `make dev-web`.
- Config: committed `.env.example` files for the root, `backend/` and `frontend/`.
- Model providers: Azure OpenAI by default; OpenAI, or Ollama fully offline with
  `compose.ollama.yml`.
- Step-by-step verification guides: `docs/verify/phase-1.md` to `phase-6.md`.

**Why 1 point and not 2.**

- Running the app needs Azure OpenAI keys (or a local Ollama setup). A grader without those
  cannot run it end to end.
- Evaluation fixtures (`backend/tests/fixtures/*.pdf`) are git-ignored, and `sit7101.pdf` is
  not in the repo at all, so `make eval` cannot run from a clean clone.

**Gap to 2 points.**

- Say in the README which option a grader should use, and give the Ollama path as a complete
  alternative (it needs no keys).
- Provide the eval PDFs: either commit the four public datasheets (they are public, but check
  the licence first) or add a script that downloads them, with the sit7101 URL already listed in
  `docs/eval/README.md`.

---

## Bonus points

### Evaluation bonus

- **B1 Hand-crafted ground truth (2, confirm).** The golden sets are hand-written, each question
  has a stated purpose (for example "Symbol-font µ read as m in the text layer"), and
  `docs/eval/README.md` documents the format. Confirm that you wrote them by hand and not with
  an LLM, since the rubric depends on it.
- **B2 Manual evaluation (0 now, 2 possible).** Not done. Run `make eval`, read every answer
  against the datasheet, and record the agreement in `docs/verify/eval-results.md`. This is
  the cheapest bonus once the live run works.

### Monitoring bonus

- **B3 User feedback (0 now, 1 possible).** Not built. A thumbs up/down on each answer, stored
  with the `app_tid`, would do it. It needs a small endpoint and a table, so it is medium effort.
- **B4 Logs to a ground-truth dataset (0 now, 2 possible).** Not built. The runner already
  syncs golden sets to Langfuse datasets, but it does not build them from production logs.

### Best coding practices

- **B5 Containerization (1).** `docker-compose.yml` runs Postgres (pgvector), the API, the
  worker and the web UI in containers; `backend/Dockerfile` and `frontend/Dockerfile` build the
  images; the add-on files run Langfuse and Ollama.
- **B6 `docker-compose up` starts everything (2).** `docker-compose.yml` includes the worker
  (so ingestion works), and `make up` also creates the env files. Optional add-ons (Langfuse,
  Ollama, GPU) are opt-in through `COMPOSE_FILE`.
- **B7 Makefile (1).** `Makefile` covers setup, up, down, logs, dev targets, `ai-test`,
  `ai-security`, `test-integration`, `test-parser` and `eval`.
- **B8 uv (1).** `backend/pyproject.toml` and `backend/uv.lock`; the CI uses `uv sync --frozen`.
- **B9 CI/CD (2).** `.github/workflows/ai-gates.yml` runs on every pull request: the wrapper
  check, `make ai-test` (lint, types, tests, coverage), gitleaks, and `make ai-security`
  (bandit, pip-audit, semgrep, npm audit). It does not run `make eval` yet. Confirm the
  workflow is green on GitHub before submitting; this was not checked here.

### Additional bonus

- **B10 UI (1).** A React and Vite web app (`frontend/`) with library upload, a chat panel with
  citations, a PDF viewer that highlights the source box, and diagram mode (`frontend/src/features/`).
- **B11 Cloud deployment (0).** Not deployed. Only worth it if there is time left after the
  points above; the work is mainly hosting the compose stack and the Azure settings.

---

## Priority list before the 7 Dec deadline

Ordered by points gained per hour of work. The first item blocks most of the others.

1. **Fix the Azure chat deployment name and run `make eval` live.** The human must do this
   (`backend/.env`, Azure portal). Save the table to `docs/verify/eval-results.md`. This
   unlocks criterion 6, B2 and the retrieval numbers.
2. **Manual review of the answers (B2, +2).** Use the table from step 1; mark each answer correct or not.
3. **Fix the README (criteria 1, 7 and 8).** Replace the stale status line. Add short sections for
   Evaluation (how to run `make eval`), Tests (`make ai-test`, `make test-integration`), Monitoring
   (how to open Langfuse and find a trace by `app_tid`), and Which setup to use (Azure or Ollama).
   Keep it short.
4. **Record one tuning comparison (criterion 6 to 3, criterion 2 to 2).** Run the golden sets with
   the two existing engines (`agent` vs `workflow`) and, if time allows, with vector-only vs hybrid
   search. Put the numbers and the decision in `docs/verify/eval-results.md`.
5. **Provide the eval PDFs (criterion 8 to 2).** A download script or a note with exact sources.
6. **Optional, if time allows:** the LLM judge (criterion 5 and 6), thumbs feedback (B3), or cloud
   deployment (B11). Each is medium to large effort.

## Before submitting

- The working tree on `feat/phase-6-diagram-mode` has many modified files that are not committed
  yet. Decide which branch and commits the grader should see.
- Do not push or open a PR without your explicit approval (the repo's pipeline rules require it).
- Known issues to mention honestly in the submission, not hide: the symbol-font unit parsing
  problem, the skipped `sit7101` set, and the manual UI checks in `docs/verify/phase-5.md` and
  `phase-6.md`, which are not yet run.
