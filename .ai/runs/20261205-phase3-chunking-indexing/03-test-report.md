# Test report: 20261205-phase3-chunking-indexing

Tests were run on the combined branch (Phase 3 and Phase 4 code together), because the two
phases share files and gates. Counts are for the whole branch.

## Acceptance criteria coverage
| AC | Test(s) | Result |
|----|---------|--------|
| AC1 multi-group tables repeat header and group row | `test_chunking.py::test_a_table_is_split_by_group_and_repeats_header_and_group_row`, `test_long_tables_split_into_chunks_without_repeating_data_rows` | pass |
| AC2 continued table keeps both pages | `test_chunking.py::test_a_table_that_continues_on_the_next_page_keeps_both_pages_in_every_chunk` | pass |
| AC3 `embed_text` header, `text` without it | `test_chunking.py::test_embed_text_has_a_header_and_text_does_not`, `test_empty_header_parts_are_omitted_cleanly` | pass |
| AC4 sentence overlap, no section crossing, figure chunks | `test_chunking.py::test_prose_chunks_overlap_by_whole_sentences_up_to_the_overlap_budget`, `test_headings_are_boundaries_and_never_chunks_and_nothing_crosses_a_section`, `test_a_figure_gives_a_caption_chunk_and_a_vision_model_chunk` | pass |
| AC5 size budget, oversized row kept and warned | `test_chunking.py::test_a_single_row_longer_than_max_chars_is_kept_whole_and_warned`, `test_an_oversized_sentence_is_split_within_the_budget` | pass |
| AC6 Pg and fake pass the vector contract | `tests/integration/test_pg_indexing.py::test_pgvector_index_meets_the_vector_index_contract`; `tests/unit/library/test_vector_index_contract.py::test_the_fake_meets_the_vector_index_contract` | pass (unit and integration) |
| AC7 keyword search for part numbers and units; idempotent; searchable only when ready | `test_pg_indexing.py::test_keyword_search_finds_part_numbers_units_and_symbols`; `test_ingestion_indexing.py::test_a_ready_document_has_chunks_vectors_and_keyword_tokens`, `test_indexing_the_same_document_again_replaces_instead_of_adding`, `test_search_finds_the_document_only_once_it_is_ready`, `test_the_document_is_not_ready_while_its_vectors_are_written` | pass |
| AC8 embedder: batches of 64, dimensions toggle, 429 retry, timeout, length check, no key leak | `tests/unit/library/test_embedder.py` (`test_texts_go_out_in_batches_of_64_and_keep_their_order`, `test_dimensions_are_sent_only_when_the_model_takes_them`, `test_a_429_is_retried_with_backoff_and_then_succeeds`, `test_a_timeout_is_an_embedding_error`, `test_the_api_key_never_reaches_the_error_or_the_logs`, `test_a_wrong_vector_length_is_rejected_without_leaking_input`) | pass (fake HTTP transport; no live provider) |
| AC9 model stored, mismatch detected | `test_ingestion_indexing.py::test_the_embedding_check_reports_and_logs_a_model_mismatch`; `test_vector_index_contract.py::test_embedding_models_follow_the_stored_vectors` | pass |
| AC10 KPIs, `sql()`, coverage >= 80% | `test_ingestion_indexing.py::test_the_stage_kpis_cover_chunk_embed_and_index`; `test_embedder.py::test_model_kpis_count_calls_time_and_tokens`; architecture tests; `make ai-test` coverage 91.04% | pass |

## Command output (summary)
```
make ai-test
  unit:        603 passed, 52 deselected (integration), 1 warning (docling DeprecationWarning)
  coverage:    91.04% (required 80%)
  ruff check:  All checks passed!  (ruff format: no changes)
  mypy:        Success: no issues found in 150 source files
  frontend:    typecheck ok; vitest 6 passed (2 files)
  ai-check:    Checked 0 changed file(s).

scripts/with-dev-env.sh uv run python -m pytest -m integration -q -p no:cacheprovider
  40 passed, 615 deselected   (real Postgres 17 + pgvector, `make dev-db`)
```
No race detector: the backend is Python, so there is no `-race` equivalent in the gate.

## Failures found and fixed during the run
- mypy: integration tests called `ProcessNextJob` without the new ports. Fixed call sites.
- mypy: shared contract typed `list[UUID]` where `Sequence[UUID]` is needed. Fixed.
- Integration: `FakeEmbedder` produced 32-dim vectors (SHA-256 length). Fixed to cycle the digest to 1024.
- ruff format: one test file reformatted.

## Gaps
- Live embedding provider (Azure OpenAI, OpenAI, or Ollama) was not called: the embedder is tested against a fake HTTP transport only. Ollama was not running on this machine during the run.
- Live end-to-end ingestion of the datasheet fixtures through the API and worker was not run. It needs the full stack and a model provider. The fixtures are not opened by the agent (AGENTS.md sensitive-file rule).
- `make eval` against live models was not run (Phase 4 notes).

Verdict: PASS
