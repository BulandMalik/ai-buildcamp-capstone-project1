# Test report: 20261205-phase4-assistant-evals

Run together with Phase 3 on the same branch; the command output and totals are in
`../20261205-phase3-chunking-indexing/03-test-report.md`. This file maps Phase 4 criteria.

## Acceptance criteria coverage
| AC | Test(s) | Result |
|----|---------|--------|
| AC1 `[n]` markers kept, invalid removed, `final` with citations | `tests/unit/qa/test_workflow_assistant.py::test_an_invalid_marker_is_removed_and_the_value_is_not_cited`, `test_retrieves_once_then_answers_with_a_cited_value`; `test_chat_router.py::test_streams_steps_tokens_and_a_final_answer_with_resolved_citations` | pass |
| AC2 out-of-scope refused with no retrieval and no answer call | `test_workflow_assistant.py::test_out_of_scope_is_refused_before_any_retrieval_or_model_call`; agent engine: existing `tests/unit/qa/test_langgraph_assistant.py` (unchanged) | pass |
| AC3 uncited spec value becomes not-found | `test_workflow_assistant.py::test_a_spec_value_without_a_citation_becomes_not_found`; agent engine: `test_scope_and_final_gate.py` and `test_langgraph_assistant.py` | pass |
| AC4 vision-model source labelled approximate | `test_workflow_assistant.py::test_a_source_marked_as_read_from_a_figure_is_labelled_approximate`; `test_chat_router.py::test_the_source_tag_of_a_figure_reaches_the_citation` | pass |
| AC5 rev6 and rev10 both retrievable in one question | **not verified**: needs the `esd5581` fixtures ingested and a live model. Unit tests cover the ready-document listing only (`test_ready_documents.py::test_lists_title_revision_and_pages_of_ready_documents_in_the_order_asked`) | not run live |
| AC6 provider failure: readable `error` event, stream ends | `test_chat_router.py::test_a_provider_failure_ends_the_stream_with_a_readable_error`; `test_workflow_assistant.py::test_a_model_failure_propagates_to_the_caller` | pass |
| AC7 `make eval` prints the metrics | `tests/unit/test_eval_runner.py::test_the_table_shows_percentages_counts_and_failed_cases`, `test_summary_averages_only_the_cases_where_a_score_applies`, `test_a_document_that_fails_to_index_is_reported_not_used`, `test_missing_fixtures_are_skipped_and_others_uploaded_then_waited_for`; live run **not done** | partly (unit only) |
| AC8 engine chosen from settings, default `agent`, route mounted | `tests/unit/test_wiring.py::test_the_assistant_engine_is_chosen_by_settings_and_the_chat_route_is_mounted` | pass |
| AC9 scripted model and fakes; architecture tests; `make ai-test` green | `tests/scripted_llm.py`-style fakes in the qa tests; `tests/architecture/` (in `make ai-test`) | pass |
| AC10 `assistant.*` KPIs, no key in logs or events | `test_workflow_assistant.py::test_gate_and_answer_kpis_are_recorded_for_a_cited_answer`; "no key in logs" is not tested separately for the qa path | partly |

## Edge cases covered
- History capped (`test_history_is_sent_with_the_question_and_capped`).
- Question trimmed; invalid requests rejected before any work (`test_the_question_is_trimmed_and_history_is_passed_to_the_model`, `test_invalid_requests_are_rejected_before_any_work`).
- Model says "not found": kept, counted as passed (`test_the_model_saying_not_found_is_kept_and_counted_as_passed`).
- SSE event parsing with multi-line data (`test_parse_sse_reads_events_with_multi_line_data_and_ignores_noise`).
- Eval: a question whose fixture is missing is skipped without a request; an `error` event is an error result, not a score; transport failure is an error result.
- Callbacks receive the request's app_tid (`test_langchain_chat_model.py::test_callbacks_receive_the_app_tid_of_the_request`).

## Failures found and fixed during the run
- `/api/chat` returned 404 in the mounted app (double `/api` prefix). Fixed in `chat.py`; test client now mounts with `prefix="/api"`.
- Token join dropped spaces in two fake models. Fixed with `re.findall`.
- Duplicate wiring test. Removed.

## Gaps
- AC5 and the live half of AC7 need a running stack, ingested fixtures and a model provider. Not run.
- `tests/fixtures/sit7101.pdf` missing, so the `sit7101` eval cases are skipped.

Verdict: PASS (unit, integration and architecture gates). Live eval: not run.
