# Implementation notes: 20261205-phase4-assistant-evals

Branch: `feat/phase3-4-chunking-assistant` (shared with Phase 3; one commit, see `05-pr.md`).

## How this was built
- Same as Phase 3: the `implementer` subagent aborted, so the orchestrator carried out the role
  directly against `01-plan.md`.

## Files changed (Phase 4 scope)
| File | Change |
|------|--------|
| `backend/src/procurement_app/qa/application/workflow.py` | New. `WorkflowAssistant`: scope check, one retrieval over the selected documents, one model call with numbered sources and the last 6 turns, then the same citation gate. `run()` and `stream()` |
| `backend/src/procurement_app/qa/application/prompts.py` | `WORKFLOW_SYSTEM_PROMPT`, `format_workflow_question()`; sources marked approximate when read from a figure |
| `backend/src/procurement_app/qa/adapters/inbound/chat.py` | New. `POST /api/chat` (SSE: `step`, `token`, `final`, `error`); request limits (20 documents, 20 history turns); provider failure becomes a readable `error` event |
| `backend/src/procurement_app/qa/adapters/outbound/langchain_chat_model.py` | New. `LangChainChatModel`: the `ChatModel` port on LangChain; streams text; passes per-question callbacks |
| `backend/src/procurement_app/qa/adapters/outbound/langgraph_assistant.py` | `_no_callbacks` renamed to public `no_callbacks` |
| `backend/src/procurement_app/library/domain/models.py` | `Document.display_title` (part family, else filename) for chunk headers and the catalog |
| `backend/src/procurement_app/library/application/ingestion.py` | Uses `display_title` |
| `backend/src/procurement_app/library/application/published.py` | `ListReadyDocuments` (id, title, revision, page count of ready documents) for the assistant catalog |
| `backend/src/procurement_app/bootstrap/catalog.py` | New. `LibraryCatalog`: adapts `ListReadyDocuments` to qa's `DocumentCatalog` port (qa never imports library) |
| `backend/src/procurement_app/bootstrap/container.py` | `build_qa()`: picks the engine from `PROCUREMENT_QA_ENGINE` (`agent` default, `workflow`) |
| `backend/src/procurement_app/bootstrap/main.py` | Mounts `chat_router` under `/api` |
| `backend/src/procurement_app/evaluation/runner.py` | New. `make eval`: uploads missing fixtures, waits for ready, asks each question over `/api/chat`, scores with `scoring.py`, prints a table; with Langfuse on, syncs datasets, records an experiment, attaches scores to traces |
| `Makefile` | `eval` target runs the runner through `scripts/with-dev-env.sh` |
| `backend/tests/unit/qa/test_workflow_assistant.py`, `test_chat_router.py`, `test_langchain_chat_model.py` | New unit tests (scripted model, fakes) |
| `backend/tests/unit/library/test_ready_documents.py` | New |
| `backend/tests/unit/test_eval_runner.py` | New |
| `backend/tests/unit/test_wiring.py` | Engine selection and `/api/chat` mounted |
| `docs/codebase-guide.md` | Rows for every new file |

## Key decisions (see `01-plan.md`, D1 to D6)
- Two engines behind one `Assistant` port; `agent` (LangGraph) stays the default; `workflow` is a fixed pipeline with no tool loop.
- Citation gate and scope guard are shared rules (`finalize_answer`, `scope.py`); no weakening for the eval.
- The chat route streams the same events for both engines.
- `make eval` talks to a running API over HTTP (the same path the web client uses), so the scores measure the real app.

## Fix loops
- Loop 1: `/api/chat` route had `prefix="/api"` and `create_http_app` adds `/api` again, giving `/api/api/chat`. Removed the router prefix (library router does the same with `/documents`).
- Loop 2: SSE test helpers used `split(" ")`, which dropped spaces in the expected text. Use `re.findall(r"\S+\s*", reply)`.
- Loop 3: duplicated wiring test (from an aborted run) removed; the route check now uses `create_app(...).openapi()["paths"]`.
- Loop 4: mypy in `evaluation/runner.py`: Langfuse `LocalExperimentItem` and `Evaluation` types; a variable reused with two types in `ensure_documents`.
- Loop 5: ruff E501 in the runner docstring.

## Follow-ups (out of scope)
- Live `make eval` against Azure/OpenAI/Ollama and the datasheet fixtures (see `03-test-report.md`).
- `tests/fixtures/sit7101.pdf` is missing from this checkout; its eval cases are skipped with a warning.
- Mutable GitHub Action tag (pre-existing semgrep finding, see `04-security-report.md`).
