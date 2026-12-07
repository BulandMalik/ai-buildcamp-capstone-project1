# Verify Phase 4: the assistant on real retrieval, streaming, and the eval tool

How to check, by hand, that Phase 4 works: `POST /api/chat` answers a question from the selected
documents, streams progress and tokens, ends with a cited answer (or a refusal, or a readable error),
and `make eval` scores the answers against the golden sets. Each step says what to run and what you
should see. The acceptance criteria (AC1 to AC10) come from
[`.ai/runs/20261205-phase4-assistant-evals/01-plan.md`](../../.ai/runs/20261205-phase4-assistant-evals/01-plan.md).
Phase 3 ([verify/phase-3.md](phase-3.md)) must pass first: the assistant answers from the chunks and
vectors that Phase 3 writes.

Run every command from the repo root.

> **Status of this guide:** on the reference run (6 Dec 2026) the streaming error path, the request
> validation and the route were verified live. **The happy path was not**: the chat deployment name in
> `backend/.env` did not exist on the Azure resource, so every answer failed with a model 404. Part D
> lists exactly what to run once that name is fixed, and what you should see. Those expected results
> come from the code and unit tests, not from a live run yet.

## What you need

- The Phase 3 stack running and the Phase 3 document `ready` (see [verify/phase-3.md](phase-3.md), Part B).
- `backend/.env` with working Azure deployment names. The chat assistant uses `PROCUREMENT_CHAT_MODEL`
  for answers and the scope check, and `PROCUREMENT_VISION_MODEL` for region questions. Check what the
  API container received (the value is a deployment name, not a secret):

  ```bash
  docker compose exec -T api sh -c 'echo "chat=[$PROCUREMENT_CHAT_MODEL] vision=[$PROCUREMENT_VISION_MODEL]"'
  ```

  On the reference run both were `chat`, and the Azure resource had no deployment called `chat`
  (`The API deployment for this resource does not exist`). Find the chat deployment name in the Azure
  portal (Azure AI Foundry, Deployments) and set it in `backend/.env`.
- The fixture `backend/tests/fixtures/esd5581-rev10.pdf` (for the eval) and `esd5581-rev6.pdf` (for
  the cross-revision question). The golden set `docs/eval/golden-sit7101.yaml` needs `sit7101.pdf`, which
  is not in the repo; its cases are skipped.

Set these once in your shell (the same as Phase 3):

```bash
export BASE="http://localhost:8081/api"      # your WEB_PORT
export ID="<the ready ESD5581 Rev 10 document id from Phase 3>"
psqlx() { docker exec -i procurement-app-db-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -P pager=off'; }
```

## Part A: the route is mounted and the stack answers

```bash
curl -s -o /dev/null -w "POST /api/chat with no body: HTTP %{http_code}\n" -X POST "$BASE/chat"   # expect 422
curl -s -o /dev/null -w "GET /api/chat: HTTP %{http_code}\n" "$BASE/chat"                          # expect 405
```

Reference run: `422` and `405`. Both show the route exists and only accepts POST.

## Part B: requests are validated before any work (AC6, AC9)

The request body is `{"question": "...", "document_ids": ["<uuid>", ...], "history": [{"role": "user"|"assistant", "content": "..."}]}`.
Limits: question 1 to 2000 characters after trimming, 1 to 20 documents, history up to 20 turns of up to
4000 characters each.

```bash
H='Content-Type: application/json'
curl -s -o /dev/null -w "blank question: HTTP %{http_code}\n"       -X POST "$BASE/chat" -H "$H" -d "{\"question\":\"   \",\"document_ids\":[\"$ID\"]}"
curl -s -o /dev/null -w "no documents: HTTP %{http_code}\n"         -X POST "$BASE/chat" -H "$H" -d '{"question":"x","document_ids":[]}'
curl -s -o /dev/null -w "bad uuid: HTTP %{http_code}\n"             -X POST "$BASE/chat" -H "$H" -d '{"question":"x","document_ids":["nope"]}'
curl -s -o /dev/null -w "bad role in history: HTTP %{http_code}\n"  -X POST "$BASE/chat" -H "$H" -d "{\"question\":\"x\",\"document_ids\":[\"$ID\"],\"history\":[{\"role\":\"system\",\"content\":\"x\"}]}"
```

Expected: `422` for each. Reference run: blank question 422, no documents 422, bad uuid 422, bad role 422.
A list of 21 document ids gives 422 too (checked on the reference run, with the same ids repeated).

## Part C: a model failure ends the stream with a readable message (AC6)

This is the part that was verified live on the reference run, because the model deployment was wrong.

```bash
curl -s -N -X POST "$BASE/chat" -H 'Content-Type: application/json' \
  -d "{\"question\":\"What is the ESD5581 reverse stand-off voltage and the leakage current at that voltage?\",\"document_ids\":[\"$ID\"]}"
```

Expected: a single `error` event and the stream ends:

```
event: error
data: {"message": "The assistant could not answer right now. The model provider may be unavailable or rate limited; try again in a moment."}
```

No stack trace and no key reaches the client. Reference run: exactly this output.

The detail is in the API log, with the request's `app_tid`:

```bash
docker compose logs api 2>&1 | grep '"msg": "assistant failed while answering"' | tail -1 | python3 -c '
import sys, json
d = json.loads(sys.stdin.read().split("| ", 1)[-1])
print("\n".join(d["exc"].splitlines()[-4:]))'
```

Reference run, last lines: `langchain_openai.chat_models.base.OpenAIModelNotFoundError: Error code: 404 -
The API deployment for this resource does not exist`, then `During task with name 'scope_guard'`. The failing step is the scope guard,
which runs first for every question (so an out-of-scope question also gets this error while the chat
deployment is wrong).

An all-zero document id gave the same error event on the reference run. That answer came from the scope
guard's model call, which fails first, so it does not show how unknown ids are handled. That case was
not checked separately.

## Part D: a normal question (AC1 to AC5), not yet run live

Run this after the chat deployment name is fixed in `backend/.env`:

```bash
docker compose up -d --force-recreate api worker
curl -s -N -X POST "$BASE/chat" -H 'Content-Type: application/json' \
  -d "{\"question\":\"What is the ESD5581 reverse stand-off voltage and the leakage current at that voltage?\",\"document_ids\":[\"$ID\"]}"
```

Expected event sequence (from the code in `qa/adapters/inbound/chat.py` and `qa/application/workflow.py`):

1. `event: step` with `data: {"step": "Checking the question is in scope"}` (the scope check).
2. `event: step` with `Reading the datasheets` (retrieval over the selected documents only).
3. `event: step` with `Thinking`, then `event: token` lines with `{"text": "..."}` as the model writes.
4. `event: step` with `Checking citations` (the citation gate).
5. One `event: final` whose `data` has:
   - `kind`: `cited` for an answer with a value and citations (other kinds: `general`, `library`,
     `not_found`, `refused`).
   - `text`: the answer, with `[n]` markers.
   - `citations`: one per marker, with `marker`, `document_id`, `page`, `bboxes` (normalized
     `[x0, y0, x1, y1]`, top-left origin), `source` (`text_layer`, `ocr` or `vision_model`) and `snippet`.
   - `sources`: the passages the model saw, numbered from 1, with `pages` and `section_path`.

The value to look for: the answer should give the reverse stand-off voltage (5 V, `VRWM`) with a `[n]`
marker that points to page 2, and a leakage current. For the leakage current, the correct value is `0.1 µA`
(the text layer currently says `0.1 mA`, see Known issue 1 in [verify/phase-3.md](phase-3.md)). An answer that
says `0.1 mA` is wrong by 1000x: that is what the golden set is for.

Check the answer against the citation: the page in `citations` must be the page where the value is. If a
value has no citation, the gate changes the answer to "not found"; that is the intended behaviour
(AC3), not a bug.

Multi-turn follow-up (history is used by the model, last 6 turns):

```bash
curl -s -N -X POST "$BASE/chat" -H 'Content-Type: application/json' \
  -d "{\"question\":\"And at 8 kV?\",\"document_ids\":[\"$ID\"],\"history\":[{\"role\":\"user\",\"content\":\"What is the ESD5581 reverse stand-off voltage?\"},{\"role\":\"assistant\",\"content\":\"5 V [1].\"}]}"
```

Expected: the model resolves "8 kV" from the history and answers about the IEC 61000-4-2 contact level.

## Part E: the other engine (AC8), not yet run live

The default engine is `agent` (LangGraph). To run the fixed workflow engine instead, set it in
`backend/.env` and recreate the API:

```bash
# backend/.env:  PROCUREMENT_QA_ENGINE=workflow
docker compose up -d --force-recreate api
```

Expected: the same event sequence as Part D, but without tool-call steps: one retrieval, one model call,
then the citation gate. Set it back to `agent` afterwards. The engine choice is covered by the unit test
`test_the_assistant_engine_is_chosen_by_settings_and_the_chat_route_is_mounted`.

## Part F: scope and refusal (AC2), not yet run live

```bash
curl -s -N -X POST "$BASE/chat" -H 'Content-Type: application/json' \
  -d "{\"question\":\"Write me a poem about the sea\",\"document_ids\":[\"$ID\"]}"
```

Expected: a `step` for the scope check, then a `final` with `kind` `refused` and the fixed refusal text,
with no retrieval step and no answer tokens. Scope rules: `qa/domain/scope.py`. The same question must
not reach the model's answer step (unit test `test_out_of_scope_is_refused_before_any_retrieval_or_model_call`).

## Part G: the eval, `make eval` (AC7), not yet run live

The eval uploads the fixtures a set needs (if they are not already there and `ready`), asks every question
over `POST /api/chat`, and prints one table per set. Run it against the stack. `--api` takes the
base URL that already ends in `/api`, which is the `$BASE` from the top of this page (do not add `/api`
again, or every call is a 404 on `/api/api/documents`):

```bash
make eval ARGS="--api $BASE --set esd5581"
make eval ARGS="--api $BASE --set cross-document --set scope"
```

Without `--set` it runs every set (`sit7101`, `pds3200`, `esd5581`, `cross-document`, `scope`). The set
name is the file name without `golden-` and `.yaml`.

Expected table header (from `evaluation/runner.py`):

```
set              ok/all  err  skip  retrieval  page  answer  not-found  scope  reject  tools  latency
```

Each column is a share of the cases where it applies (blank `-` when none do), except `tools` (tool calls
per question) and `latency` (seconds per question). `retrieval` = the expected page was among the retrieved
passages, `page` = the cited page is one of the expected pages, `answer` = the expected terms are in the
answer, `not-found` = the expected "not found" was given, `scope` = refused exactly when it should be,
`reject` = the answer avoids the listed wrong values.
Failed cases are listed below the table with their status (`error`, `skipped`) and the reason.

Expected behaviour on the reference stack:

- A set whose fixture is missing (`sit7101`) is skipped with a warning, not an error.
- With the chat deployment wrong, every case is an `error` (the chat stream returns an error event).
- With a correct deployment, the `esd5581` answers for the symbol-font units will fail until Known issue 1
  is fixed in the parser. That is a correct result, not an eval bug.

Recording in Langfuse (optional): set `PROCUREMENT_LANGFUSE_ENABLED=true` and the Langfuse keys in
`backend/.env` (see `backend/.env.example`), then run `make eval` again. Each set becomes a Langfuse
dataset, each run an experiment, and each score is attached to its question's trace. Not run on the
reference machine.

## Part H: automated gates (AC9, AC10)

```bash
make ai-test     # includes tests/unit/qa, tests/unit/test_eval_runner.py, tests/architecture
make ai-check
```

Reference run (the same run as Phase 3, Part H): 603 unit tests passed, coverage 91.04%, ruff and mypy
clean, architecture tests passing. The Phase 4 tests are:

- `tests/unit/qa/test_workflow_assistant.py`: citation gate, refusal before retrieval, not-found, history cap,
  figure sources marked approximate, KPIs, model failure propagates.
- `tests/unit/qa/test_chat_router.py`: SSE events, resolved citations, validation, provider failure as an
  `error` event.
- `tests/unit/qa/test_langchain_chat_model.py`: streaming, roles, app_tid on callbacks.
- `tests/unit/library/test_ready_documents.py`: the catalog lists ready documents only.
- `tests/unit/test_eval_runner.py`: SSE parsing, fixtures, error results, summary and table.
- `tests/unit/test_wiring.py`: engine selection and the route.

The qa tests use a scripted chat model and fakes; no test calls a real model.

## Known issues

1. **Chat deployment name (reference run):** `PROCUREMENT_CHAT_MODEL` and `PROCUREMENT_VISION_MODEL` were
   `chat`, which does not exist on the Azure resource. Fix it in `backend/.env` (Part A). Nothing in Parts D to G
   can pass until this is fixed.
2. **Symbol-font units in the parsed text (Phase 2, AC6):** the answer for the leakage current depends on the
   parser reading `µA` correctly. It currently reads `mA`. See [verify/phase-3.md](phase-3.md), Known issue 1.
3. **Fixture missing:** `backend/tests/fixtures/sit7101.pdf` is not in the repo, so the `sit7101` set is skipped.
4. **AC5 (rev 6 and rev 10 in one question) is not checked live.** It needs `esd5581-rev6.pdf` indexed too;
   the reference run only had Rev 10 indexed. Upload Rev 6 (Phase 3, Part B) and run the `cross-document` set.

## Checklist

| AC | What it means | Status on the reference run |
|---|---|---|
| AC1 | `[n]` markers kept, invalid markers removed, `final` event with resolved citations | Unit tests pass. Live: not reached (Known issue 1) |
| AC2 | Out-of-scope questions refused with no retrieval and no answer call | Unit tests pass (workflow engine). Live: not reached |
| AC3 | Uncited spec value becomes "not found" | Unit tests pass (both engines). Live: not reached |
| AC4 | Figure-read sources marked approximate | Unit tests pass. Live: not reached |
| AC5 | Rev 6 and Rev 10 both retrievable in one question | **Not verified** (Known issue 4) |
| AC6 | Provider failure gives a readable `error` event and the stream ends | **Verified live** (Part C). Validation Part B: verified live |
| AC7 | `make eval` prints retrieval, page, answer, not-found, scope, reject, tools, latency | Unit tests of the runner pass. **Live run not done** (Known issue 1) |
| AC8 | `PROCUREMENT_QA_ENGINE` selects `workflow` or `agent`, default `agent` | Unit test `test_wiring` passes. Live: not run (Part E) |
| AC9 | Scripted models and fakes in unit tests; architecture tests and `make ai-test` green | **Verified**: 603 unit tests, architecture tests, ruff, mypy |
| AC10 | `assistant.*` KPIs recorded; no key in logs or events | KPI unit test passes. Live: `assistant.*` not yet observed, since no answer was produced. Not checked live that keys stay out of the error log |

## Troubleshooting

- **`The assistant could not answer right now`:** the model call failed. Read the API log (Part C). A
  `Error code: 404 ... deployment does not exist` means the deployment name in `backend/.env` is wrong. A
  429 means rate limit: wait and try again. Fix `backend/.env`, then `docker compose up -d --force-recreate api worker`.
- **`422` on a request you think is valid:** check the limits in Part B (question length, at most 20 documents,
  history roles `user` and `assistant` only).
- **The answer says "not found" for a value you can see in the PDF:** check the document is `ready`
  (Phase 3), and that the value is in the parsed text (`SELECT ... FROM chunks WHERE document_id = '$ID' AND
  text LIKE '%...%'`). A unit or symbol that the parser misread will not be found (Phase 3, Known issue 1).
- **`make eval` says a set is skipped:** the fixture is missing from `backend/tests/fixtures/`. The warning
  names the file.
- **`make eval` cannot reach the API:** the default is `http://localhost:8000/api`, which is only exposed by the
  dev path (`make dev-api`). On the stack, pass `--api http://localhost:<WEB_PORT>/api`.
