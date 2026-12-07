# Plan: LLM-as-judge for `make eval` (reference-based)

- Run ID: 20261206-eval-llm-judge
- Branch: feat/eval-llm-judge (stacked on feat/phase3-4-chunking-assistant until PR #3 merges,
  because `evaluation/runner.py` is in that PR)
- Status: DRAFT  <!-- DRAFT | APPROVED (by <name>, <date>) -->
- Timing: implementation starts after the Phase 5 UI work (human decision, 2026-12-06).

## Goal
`make eval` also asks an LLM judge whether each answer states the expected facts and avoids the
listed wrong values, and reports that as one extra column per set. The deterministic scores in
`evaluation/scoring.py` stay the gate; the judge is reported and calibrated before anyone treats it
as a target.

## Non-goals
- Faithfulness judging (is each claim supported by the cited passage). Deferred; the judge
  sees the answer and the golden expectations only.
- Changing the answer prompts, the scope guard, `finalize_answer()` or the deterministic scores.
- Judging in CI or in the UI.
- Writing new reference answers. The judge uses the existing `expect` and `reject` strings.

## Open questions
- Calibration labels: who hand-labels the ~20 answers in step 7? Proposed: the human; the
  implementer prepares the list.
- Langfuse score comments: attach the judge's one-line reason as the score comment only if the
  installed SDK supports it. Otherwise the reason stays in the local run output.

## Decisions (defaults, human said "start with the same model, make it configurable")
- D1 Reference-based: the prompt gets the question, the `expect` strings (must be stated), the
  `reject` strings (must not appear, a wrong unit counts as wrong) and the answer. No passages.
- D2 Judge model: `PROCUREMENT_JUDGE_MODEL` in `backend/.env.example`; empty means the chat
  deployment (`PROCUREMENT_CHAT_MODEL`), so the first run uses the same model as the answerer.
- D3 Reported, not gated: the judge column has no target in `TARGET_TEXT` until calibration is
  recorded.
- D4 On by default in `make eval`; `--no-judge` skips it (the output then matches today's).
- D5 Temperature 0, JSON-only verdict `{"correct": bool, "reason": str}`.

## Context (existing code to reuse)
- `backend/src/procurement_app/evaluation/runner.py`: `run_case`, `CaseResult.scores`, `COLUMNS`,
  `summarize`, `render_table`, `sync_langfuse` (already sends every key in `scores` to Langfuse).
- `backend/src/procurement_app/evaluation/golden.py`: `EvalCase.question`, `expect`, `reject`.
- `backend/src/procurement_app/evaluation/scoring.py`: `Score` type and `score_case`; the judge
  score is added in the runner, not in `SCORERS`, so the deterministic set is unchanged.
- `backend/src/procurement_app/bootstrap/chat_models.py`: `build_chat_model(settings)`; add an
  optional `model` argument instead of a second builder.
- `backend/src/procurement_app/bootstrap/telemetry.py`: `ModelKpiCallback` (model calls and
  tokens by `role`).
- `backend/src/procurement_app/bootstrap/settings.py` and `backend/.env.example`.
- `backend/tests/fakes.py` (add `FakeJudge` with its conformance line), `backend/tests/unit/test_eval_runner.py`.

## Design
**Port and pure logic (`evaluation/judge.py`, framework-free):**
- `class Judge(Protocol)`: `grade(question: str, expect: Sequence[str], reject: Sequence[str],
  answer: str) -> JudgeVerdict`.
- `JudgeVerdict(correct: bool, reason: str)`, a frozen dataclass.
- `build_prompt(...) -> str` and `parse_verdict(text: str) -> JudgeVerdict`. Parsing is strict:
  invalid JSON or a missing key raises `JudgeError`. It never maps to "incorrect".

**Adapter (`bootstrap/judge.py`):** `LangChainJudge` implements `Judge` with a `ChatOpenAI`
built by `build_chat_model(settings, model=settings.judge_model or settings.chat_model)`.
LangChain stays in `bootstrap/`, as the architecture rules require.

**Runner:** after `observe()`, for each `ok` case call the judge (sequential). Put
`judge_correct` (1.0 or 0.0) in `CaseResult.scores`. On `JudgeError` or a transport error, leave
the score out for that case, log a warning, and keep the deterministic scores. Add a `judge` column
after `reject`. Print `judge` in `TARGET_TEXT` only once calibration is recorded.

**Telemetry:** judge calls go through the same chat model callback. Check that they appear with
`role` set to `judge`; if the callback cannot label them, add the role value to `shared/kpis.py` first.

## Steps
1. Settings: `judge_model: str | None = None` in `bootstrap/settings.py`, and
   `PROCUREMENT_JUDGE_MODEL=` in `backend/.env.example`. Files: `bootstrap/settings.py`,
   `backend/.env.example`. Verify: settings unit test reads the variable; empty falls back to chat.
2. Pure judge module: `Judge`, `JudgeVerdict`, `JudgeError`, `build_prompt`, `parse_verdict`.
   Files: `evaluation/judge.py`. Verify: unit tests for prompt contents (question, expect,
   reject, answer present; no passages) and for strict parsing (valid, prose-wrapped, missing key).
3. Adapter: `LangChainJudge` and the `model` argument on `build_chat_model`. Files:
   `bootstrap/judge.py`, `bootstrap/chat_models.py`. Verify: unit test that the built client uses
   the judge model name (no network).
4. Fake: `FakeJudge` in `tests/fakes.py` plus the static conformance line. Verify: `make ai-test`.
5. Runner: `--no-judge`, judge call per ok case, `judge` column, failure handling.
   Files: `evaluation/runner.py`, `tests/unit/test_eval_runner.py`. Verify: table with and
   without the judge; a `JudgeError` leaves the score unset and prints a warning.
6. Telemetry check: judge calls labelled `role=judge`. Files: `bootstrap/telemetry.py` and,
   if needed, `shared/kpis.py`. Verify: unit test of the callback label.
7. Calibration (manual, needs the human): ~20 answers across the sets, hand-labelled correct or
   not. Run the judge on them twice and record agreement with the labels and the run-to-run
   change. Files: `docs/verify/judge-calibration.md`. Verify: numbers in the doc.
8. Docs: `docs/eval/README.md` (judge section), `docs/architecture.md` 11.5 (replace "can be
   added later"), `docs/codebase-guide.md` rows for new files. Verify: link check and review.

## Acceptance criteria
- [ ] AC1: `make eval` prints a `judge` column per set; `make eval ARGS="--no-judge"` prints the
  same table as before this change.
- [ ] AC2: The judge prompt contains the question, expect, reject and answer, and no passage
  text (unit test).
- [ ] AC3: A valid verdict maps to 1.0 or 0.0 with its reason; malformed output raises `JudgeError`
  and never counts as incorrect (unit test).
- [ ] AC4: `SCORERS` in `scoring.py` is unchanged (test compares the key set).
- [ ] AC5: The judge model comes from `PROCUREMENT_JUDGE_MODEL`, falling back to the chat model.
  No vendor SDK import outside `bootstrap/` and `openai_compat/`.
- [ ] AC6: Judge calls are counted under `role=judge` in the model KPIs.
- [ ] AC7: Calibration results (agreement and run-to-run change on ~20 labelled answers) are
  recorded in `docs/verify/judge-calibration.md` before the judge gets a target.
- [ ] AC8: `make ai-test` passes; ruff and mypy are clean; unit tests use `FakeJudge`, not a model.

## Edge cases and risks
- Self-preference: the default judge is the answering model. Point `PROCUREMENT_JUDGE_MODEL` at a
  different deployment before trusting the numbers (the Azure resource also has `gpt-5.1`).
- Non-determinism: temperature 0 still varies between runs. Calibration step 7 measures this.
- The judge is only as good as the golden `expect` and `reject` strings. A wrong expectation makes
  the judge wrong in the same way.
- The judge cannot see passages, so it cannot tell a correct answer from a correct-looking one
  built on the wrong source. That is the deterministic citation scores' job.
- Cost and latency: one extra model call per question, about 18 per run, run sequentially.
- Output format: the model may wrap JSON in prose. Strict parsing turns that into an unset score
  with a warning, not a silent pass or fail.
- Logging: the judge reason and answer text are not put in metric labels; no ids or filenames in labels.
- Backwards compatibility: `EvalCase` and the `--no-judge` output are unchanged. `CaseResult.scores`
  gains one key.
- Timeouts: the judge model uses `settings.model_timeout_s` like the chat model.
- DB migrations: none. AuthZ: none new (the eval calls the existing API as before).
- Concurrency: none; calls are sequential.
