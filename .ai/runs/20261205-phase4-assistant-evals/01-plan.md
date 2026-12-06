# Plan: Phase 4, LangGraph assistant with cited answers + Langfuse evals

- Run ID: 20261205-phase4-assistant-evals
- Branch: feat/phase3-4-chunking-assistant (stacked on phase 3, same PR)
- Status: APPROVED (by bulandmalik, auto-approve, 2026-12-05)

## Goal
`POST /api/chat` answers a question over the selected ready documents with `[n]` citations
through the existing LangGraph agent (default) or a fixed retrieve-then-answer workflow
(`PROCUREMENT_QA_ENGINE=workflow`), streaming SSE events. `make eval` runs the golden sets
against the running API, prints per-set scores and, with Langfuse on, syncs datasets and
records a Langfuse experiment with the scores attached to each question's trace.

## Non-goals
- Phase 5 UI, Phase 6 diagram mode (`regions` stays `None`; the region tool is off).
- Multi-turn memory beyond the history the client sends.
- Changing the scope guard, prompts' rules or `finalize_answer()` to make evals pass.
- Fixing the missing `sit7101.pdf` fixture (user supplies it; the set is reported as skipped).

## Decisions (defaults, no human answer needed)
- D1 Eval runner lives in `backend/src/procurement_app/evaluation/runner.py` (AGENTS: Python
  only under `backend/`); `make eval` runs it through `scripts/with-dev-env.sh`.
- D2 Workflow uses the same scope classifier and `finalize_answer()` as the agent; one
  streamed model call after retrieval. Workflow prompt is the scaffold's rules with the
  sources in the user message (no tools).
- D3 Provider errors: the SSE handler logs the exception and emits `error` with a readable
  message (no vendor exception types cross into qa).
- D4 Chat API takes no `region` (phase 6). Request history is capped to 20 turns.
- D5 Langfuse: experiment via `Langfuse.run_experiment` with precomputed observations;
  dataset items upserted by golden id; scores attached to the assistant trace by sending
  `X-App-Tid` = eval-generated id (TraceCallbacks makes the trace id the app_tid).
- D6 Tool calls in the scorecard = number of agent tool rounds (`Reading the datasheets`
  step count); the chat stream does not expose tool names.

## Context (existing code to reuse)
- `qa/application/ports.py` (`PassageSearch`, `ChatModel`, `ScopeClassifier`, `DocumentCatalog`,
  `Assistant`, events), `qa/application/prompts.py`, `qa/domain/models.py` (`finalize_answer`),
  `qa/domain/scope.py`, `qa/adapters/outbound/langgraph_assistant.py`, `llm_scope_classifier.py`.
- `bootstrap/chat_models.py` (`build_chat_model`), `bootstrap/observability.py` (`TraceCallbacks`),
  `bootstrap/telemetry.py` (`ModelKpiCallback`), `bootstrap/settings.py` (`qa_engine`,
  `agent_max_tool_rounds`), `bootstrap/container.py`, `bootstrap/main.py`.
- `library/application/published.py` (`SearchPassages`), `library/domain/models.py` (`Document`).
- `evaluation/golden.py` (loader), `evaluation/scoring.py` (scores), `docs/eval/*.yaml`.
- `shared/kpis.py` (`QUESTIONS`, `QUESTION_DURATION`, `SCOPE`, `TOOL_CALLS`, `CITATION_GATE`).
- `tests/scripted_llm.py`, `tests/fakes.py` (`FakePassageSearch`, `FakeDocumentCatalog`,
  `FakeScopeClassifier`, `FakeChatModel`).

## Design
**Library (published):** `Document.display_title` (part family or filename; ingestion uses it too);
`ListReadyDocuments.execute(ids) -> list[ReadyDocument]` (document_id, title, revision,
page_count), skipping documents that are not ready. Bootstrap adapts it to qa's `DocumentCatalog`.

**qa application:** `WorkflowAssistant` (framework-free) implements `Assistant`:
scope check -> `search` -> one `ChatModel.stream` -> `finalize_answer` -> `FinalEvent`.
`AssistantEvent` stream: `StepEvent`, `TokenEvent`, `FinalEvent`.

**qa adapters:** `LangChainChatModel` implements `ChatModel` with `BaseChatModel.stream` and
per-run callbacks. `LangGraphAssistant` unchanged except sharing `no_callbacks`.
`qa/adapters/inbound/chat.py`: `chat_router(assistant)`: `POST /api/chat` -> `text/event-stream`
with `step`, `token`, `final` (kind, text, citations with document id, page, bboxes, source tag;
all retrieved sources with their numbers), `error`.

**bootstrap:** `QaModule(assistant)` in the container; engine chosen by `settings.qa_engine`;
`bootstrap/catalog.py` adapts `ListReadyDocuments`; `main.py` mounts the chat router.

**evaluation:** `runner.py`: uploads missing fixtures from `backend/tests/fixtures`, waits
for `ready`, runs each case over HTTP (SSE), builds `Observed`, scores with `score_case`,
prints a table per set, optionally syncs Langfuse. Exit 1 if any request failed.

## Acceptance criteria
- [ ] AC1 Answers keep `[n]` markers that point at a source; invalid markers are removed; `final`
  lists each kept citation's document id, page, bboxes and source tag, and the answer kind.
- [ ] AC2 Out-of-scope questions get the refusal with no retrieval and no model answer call (both engines).
- [ ] AC3 An uncited answer with a spec value becomes "not found" (`finalize_answer`), for both engines.
- [ ] AC4 A vision-model source is reported as approximate in the prompt sources.
- [ ] AC5 Two revisions (rev6 + rev10) are both retrievable in one question (per-revision values).
- [ ] AC6 Provider failure returns an `error` event with a readable message; the stream ends.
- [ ] AC7 `make eval` prints retrieval hit, page accuracy, answer match, not-found, scope,
  tool rounds and latency per set; Langfuse sync when enabled.
- [ ] AC8 `PROCUREMENT_QA_ENGINE=workflow` and `agent` both reachable from settings; default `agent`.
- [ ] AC9 Unit tests use the scripted chat model and fakes; architecture tests pass; `make ai-test` green.
- [ ] AC10 KPIs `assistant.*` recorded; no API key in logs or events.

## Edge cases and risks
- Empty `document_ids` or question -> 422. Documents not ready are ignored by the catalog.
- Live verification needs a running stack, a provider and the fixtures; reported honestly if not run.
- Langfuse experiment needs keys; with `langfuse_enabled=false` the runner only prints.
