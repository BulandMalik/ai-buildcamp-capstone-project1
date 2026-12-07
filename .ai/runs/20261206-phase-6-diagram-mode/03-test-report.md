# Test report: 20261206-phase-6-diagram-mode

Verdict: PASS

Branch `feat/phase-6-diagram-mode`. No production code and no existing test was changed; no new tests were needed (every AC already has at least one test). Manual browser parts of AC3/AC6/AC7 are marked "not verified (manual)" and did not affect the verdict.

Note: the first `make ai-test` run failed on one frontend test (see Failures, flaky, pre-existing, unrelated to this diff). The re-run and the two later full runs were green.

## Acceptance criteria coverage
Backend tests live under `backend/tests/`, frontend tests under `frontend/src/`.

| AC | Test(s) | Result |
|----|---------|--------|
| AC1 pinout Q&A: words + crop reach the vision model, answer pin 6 | `unit/diagram/test_diagram_api.py::test_pin_question_extracts_clk_and_sends_words_and_crop_to_the_fake_openai_server` (synthetic PDF + fake OpenAI server); `unit/diagram/test_ask_region.py::test_the_crop_words_and_question_reach_the_vision_model`, `::test_a_region_without_text_layer_words_says_so`, `::test_answer_returns_the_text_for_the_agent_tool`; `unit/library/test_pdfium_renderer.py::test_words_in_the_pinout_region_are_extracted`, `::test_a_region_without_text_gives_an_empty_string`, `::test_symbol_font_glyphs_are_decoded`, `::test_words_follow_the_displayed_orientation_of_rotated_pages`; `unit/diagram/test_vision_adapter.py::test_the_crop_goes_out_as_a_png_data_url_with_grounding_rules`; `integration/test_diagram_sit7101.py` (skipped, fixture absent, as instructed) | pass (integration skipped) |
| AC2 invalid geometry/question/page -> 422 on both routes | Region route: `unit/diagram/test_diagram_api.py::test_invalid_input_is_a_422` (parametrized: out of [0,1], zero/inverted x and y, area < 0.0005, wrong length, blank/oversized question, page 0/-1/non-int), `::test_a_page_beyond_the_document_is_a_422`; `unit/diagram/test_vision_adapter.py`/`test_ask_region.py` domain: `test_valid_region_question`, `test_invalid_region_questions`. Chat route: `unit/qa/test_chat_router.py::test_invalid_regions_are_rejected_with_422_before_any_work` (outside [0,1], zero width, inverted, tiny area, wrong length, page 0, document not in `document_ids`, bad uuid), `::test_a_region_is_validated_and_forwarded_to_the_assistant`, `::test_a_request_without_a_region_is_unchanged`; `unit/qa/test_langgraph_assistant.py::test_region_request_validation` | pass |
| AC3 404 / 409 / 503 key-safe, SSE `error` on chat, no key or base64 in errors/logs | `unit/diagram/test_diagram_api.py::test_unknown_document_is_404_and_a_document_that_is_not_ready_is_409`, `::test_a_vision_failure_is_a_503_with_a_safe_message`, `::test_provider_429_exhaustion_through_the_real_adapter_leaks_no_key_or_image` (checks response and caplog); `unit/diagram/test_vision_adapter.py::test_exhausted_retries_raise_a_key_safe_error_and_count_a_failure`, `::test_provider_errors_never_echo_the_key_or_the_image`, `::test_a_429_is_retried_with_backoff_then_succeeds`; `unit/diagram/test_ask_region.py::test_a_stored_pdf_that_vanished_is_a_document_not_found`; `unit/qa/test_chat_router.py::test_a_vision_failure_ends_the_stream_with_a_safe_error`; `unit/qa/test_langgraph_assistant.py::test_a_vision_provider_failure_is_not_swallowed`, `::test_an_unreadable_region_becomes_a_tool_note_not_a_source`; `unit/qa/test_workflow_assistant.py::test_a_vision_failure_surfaces_from_the_workflow` | pass; real provider 429 behaviour not verified (manual) |
| AC4 crops: valid PNG, top-left quadrant, <= 1600 px, `PDFIUM_LOCK` | `unit/library/test_pdfium_renderer.py::test_crop_matches_the_top_left_quadrant_without_a_y_flip`, `::test_crop_size_follows_the_region_and_dpi`, `::test_crops_never_exceed_1600_px_even_on_oversized_pages` (parametrized incl. dpi 600), `::test_a_tiny_region_still_renders_at_least_one_pixel`, `::test_page_out_of_range_is_reported`, `::test_a_missing_file_raises_file_not_found`, `::test_invalid_dpi_is_rejected`, `::test_pdfium_calls_hold_the_shared_lock`; `unit/library/test_pdfium_lock_usage.py` (existing guard) | pass |
| AC5 KPIs `diagram.questions`, `model.calls/duration/tokens` (`role="vision"`) | `unit/diagram/test_ask_region.py::test_records_a_success_kpi`, `::test_failures_are_counted_and_propagate`; `unit/diagram/test_vision_adapter.py::test_calls_duration_and_tokens_are_recorded_as_the_vision_role`, `::test_exhausted_retries_raise_a_key_safe_error_and_count_a_failure`, `::test_build_vision_model_uses_the_llm_provider_and_vision_model_setting` | pass |
| AC6 viewer diagram mode: toggle, drag, snap, ask, answer card with crop and "verify" label | `features/viewer/PdfViewer.test.tsx`: "the diagram mode toggle shows and hides the selection layer and tells the bus", "the toggle follows diagram:mode events from other features", "dragging a rectangle selects that region of the page, in either direction", "an accidental click or a sliver is not a region", "detected figures and tables of the page are loaded and clicking one snaps to its box", "a page without detected figures still allows drag-select", "asking about the region posts page, box and question and shows the exact crop with the verify label", "the region answer is plain text, never HTML", "a failed region question shows the error with its ref and allows asking again", "a blank region question is not sent", "Clear selection, a page change, closing diagram mode and deleting the document all clear the region", "a region cleared elsewhere (the chat pill) disappears from the viewer"; `features/viewer/geometry.test.ts` (drag order/clamp, min area); `shared/events.test.tsx` (replayed `diagram:mode`/`region:selected`) | pass; real Chrome/Firefox drag and layout not verified (manual, `docs/verify/phase-6.md`) |
| AC7 chat with region: `region` sent, tool called, vision-model source at selected page/bbox, click highlights | `features/assistant/ChatPanel.test.tsx`: "in diagram mode the selected region goes with the question and is cited as approximate", "the region stays selected for a follow-up question", "without diagram mode a selected region is not sent and no pill shows", "diagram mode without a selection sends a normal question", "a region of a document that is not ticked is not sent, and a hint says why", "the pill's clear button clears the region for everyone", "the diagram mode toggle tells the bus and follows it"; `chatState.test.ts` ("a question asked with a region keeps where it was asked..."); `App.test.tsx` "diagram mode end to end: pick a figure, ask in chat, the cited region highlights in the viewer"; backend `unit/qa/test_langgraph_assistant.py` (tool `ask_about_selected_region` bound and called, `final.sources[0].source is ContentSource.VISION_MODEL`, `::test_the_region_tool_is_not_offered_without_a_selected_region`), `unit/qa/test_workflow_assistant.py::test_a_selected_region_is_asked_and_becomes_source_one`, `unit/test_wiring.py::test_the_region_route_is_mounted_and_the_diagram_use_case_reaches_both_engines`, `architecture/test_context_contracts.py::test_diagram_satisfies_the_qa_region_port` | pass; real browser highlight and real LLM tool choice not verified (manual) |
| AC8 quality gates green; `docs/verify/phase-6.md` exists | `make ai-test` green (below); `backend/tests/architecture/` (contexts, ports, contracts incl. `test_qa_and_diagram_agree_on_the_smallest_selectable_region`); `frontend/src/architecture.test.ts` (no cross-feature imports, `fetch` only in `shared/api.ts`, `import.meta.env` only in `config.ts`); `docs/verify/phase-6.md` present with Chrome and Firefox checklist (boxes unchecked, manual) | pass |

## Edge cases covered
- Blank, whitespace-only and oversized (2001 chars) questions; sliver / accidental-click boxes (< 0.0005); inverted and zero-area boxes; wrong bbox length; page 0, negative, beyond page count.
- Region document not among the selected documents (422 on chat, `AssistantRequest` validation).
- Region with no text-layer words (prompt says so); page without detected figures (drag still works).
- Rotated pages (words follow displayed orientation), Symbol-font glyphs, whitespace collapse, word cap, oversized pages and 600 dpi capped at 1600 px, tiny region renders >= 1 px.
- Provider 429 retry then success, retry exhaustion, empty model answer; no key or base64 in HTTP body or captured logs.
- Region cleared by Clear, page change, leaving diagram mode, document deletion, chat pill; late bus subscribers get replayed state; answer rendered as plain text.

## Command output (summary)
```
make ai-test   (final run, exit 0)
ruff check: All checks passed! | ruff format --check: clean
mypy: Success: no issues found in 164 source files
pytest: 700 passed, 54 deselected, 1 warning; coverage 91.35% (floor 80%)
frontend typecheck: clean
vitest: 11 files, 120 tests passed

make ai-test   (first run, exit 2): backend identical (700 passed, 91%); frontend 119 passed, 1 failed
  (LibraryPanel Delete test, flaky, see Failures)

npm --prefix frontend test   x3 full + 12 library-only runs: all 120/120 passed
npm --prefix frontend run build: exit 0 (vite build ok; only the >500 kB chunk size warning)
  (build rewrote tracked frontend/tsconfig.tsbuildinfo; restored with git checkout)

cd backend && uv lock --check:  exit 0 ("Resolved 204 packages")
cd backend && uv lock --locked: exit 0
git diff backend/uv.lock backend/pyproject.toml: pyproject +1 line ("pillow>=11.0"), uv.lock +2 lines
```
uv lock consistency: `backend/uv.lock` is consistent with `backend/pyproject.toml`; the hand-edited pillow entries are accepted by uv. AC8 not failed on this point.

## Architecture checks
| Rule | Result |
|------|--------|
| `diagram` and `qa` import `library` or `bootstrap` | none found (`rg procurement_app.(library\|bootstrap)` in `diagram/` and `qa/`: no hits) |
| `library` imports `diagram`/`qa` | none (only a docstring mention of `bootstrap.parse_child` in `docling/isolated.py`, pre-existing) |
| Vendor SDK outside `openai_compat/` and `bootstrap/` | none new. Pre-existing: lazy `langfuse` imports in `evaluation/runner.py` (file not touched by this change); `pypdfium2` only in `library/adapters/outbound/pdfium/` (holds `PDFIUM_LOCK`). `diagram/adapters/outbound/openai_compat/vision.py` is the only diagram SDK site |
| `fetch(` outside `shared/api.ts` | none (non-test code); `architecture.test.ts` green |
| `import.meta.env` outside `config.ts` | none |
| New file under `db/migrations/` | none (`git status db` clean; only existing 0001 to 0003) |

## Failures
- **Flaky (pre-existing, not caused by this change):** `frontend/src/features/library/LibraryPanel.test.tsx` > "Delete asks first, then sends DELETE, removes the row, drops the selection and tells the viewer" failed once, in the first `make ai-test` run: line 204 `expect(selected).toHaveBeenLastCalledWith({ documents: [] })` received `{ documents: [{ id: "a", title: "a.pdf" }] }`. The assertion runs right after `waitFor(row gone)` without waiting for the selection event emitted by an effect, so it can race. `LibraryPanel*` files are not part of this diff. It passed in the next `make ai-test`, three more full frontend runs and 12 library-only runs. Suggested fix (for the implementer, separate from this change): wrap that assertion in `waitFor`, or emit the selection change in the same tick as the row removal.
- No other failures.

## Gaps
- Not verified (manual): Chrome/Firefox checklist in `docs/verify/phase-6.md` (real pointer drag, overlay alignment on rotated or landscape pages, crop thumbnail layout), real vision model answers, real provider 429 and timeouts, the real `sit7101.pdf` integration test (skipped by design), `make test-integration` (needs the stack).
- AC2 `page > page_count` is tested on the region route (422) but not on `/api/chat`: the chat router does not know the page count, so an out-of-range region page becomes a tool note in the agent (`test_an_unreadable_region_becomes_a_tool_note_not_a_source`) rather than an HTTP 422. This matches the design (`PageOutOfRangeError` handled in `LangGraphAssistant._run_tool`) but differs from the literal AC2 wording; consider clarifying the plan wording.
- The frontend minimum region area (`geometry.ts`) is a copy of the backend constant and is not machine-checked against it.
- The real adapter's behaviour through a real OpenAI-compatible endpoint is covered only by the fake server.

Verdict: PASS
