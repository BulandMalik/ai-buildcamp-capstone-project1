# Implementation notes: 20261205-phase3-chunking-indexing

Branch: `feat/phase3-4-chunking-assistant` (Phase 3 and Phase 4 share the branch and one commit;
see `05-pr.md`).

## How this was built
- The `implementer` subagent was aborted twice ("Error: Aborted"). The orchestrator
  (main chat) carried out the implementer's role directly, following `01-plan.md` and the
  AGENTS.md rules. The code was reviewed by running the gates, not by a separate reviewer.

## Files changed (Phase 3 scope)
| File | Change |
|------|--------|
| `backend/src/procurement_app/library/domain/chunking.py` | New. `chunk_elements()`: sentence-overlap prose chunks within a section, table row groups with the header and group row repeated, continued-table provenance, caption pairing, figure and `VISION_MODEL` description chunks, context header in `embed_text` only |
| `backend/src/procurement_app/library/application/ports.py` | `VectorIndex` gains `embedding_models`; `ChunkRepository`, `VectorIndex`, `KeywordIndex` ports used by ingestion |
| `backend/src/procurement_app/library/application/ingestion.py` | `indexing` stage: chunk, embed (batched), write chunks + vectors + keywords, then `mark_ready`; KPIs `ingestion.stage.chunk/embed/index` |
| `backend/src/procurement_app/library/application/embedding_check.py` | New. `CheckEmbeddingModel`: logs ERROR at startup when stored vectors come from another model |
| `backend/src/procurement_app/library/adapters/outbound/openai_compat/embedder.py` | New. `OpenAICompatEmbedder`: 64-item batches, `dimensions` only where the model takes it, 429 retry with backoff, timeouts, vector length check, no key in errors or logs |
| `backend/src/procurement_app/library/adapters/outbound/pgvector/vector_index.py` | New. `PgVectorIndex` (`VectorIndex` port on pgvector, HNSW cosine, iterative scan) |
| `backend/src/procurement_app/library/adapters/outbound/postgres/chunks.py` | New. `PgChunkRepository` (system of record for chunks) |
| `backend/src/procurement_app/library/adapters/outbound/postgres/keywords.py` | New. `PgKeywordIndex` (`simple` tsvector, safe `tsquery` from lexemes) |
| `backend/src/procurement_app/bootstrap/model_endpoints.py` | `build_embedder()` |
| `backend/src/procurement_app/bootstrap/container.py`, `main.py`, `worker.py` | Wire the adapters; startup embedding check |
| `db/migrations/0003_chunks_vectors.sql` | New. `chunks` (generated `tsv`, GIN index) and `chunk_vectors` (`vector(1024)`, HNSW, `embedding_model`) |
| `backend/pyproject.toml`, `backend/uv.lock` | `openai` SDK (used only in `openai_compat/` and `bootstrap/`) |
| `backend/tests/vector_index_contract.py` | New. Shared `VectorIndex` contract, run against the fake and Postgres |
| `backend/tests/fakes.py` | `FakeEmbedder` produces `dim` values (cycles the SHA-256 digest) |
| `backend/tests/integration/test_pg_indexing.py` | New. Real-Postgres tests for the vector index, chunks, keyword search |
| `backend/tests/integration/test_pg_adapters.py`, `test_api_flow.py` | `ProcessNextJob` call sites pass the new ports |
| `backend/tests/unit/library/test_chunking.py`, `test_embedder.py`, `test_vector_index_contract.py`, `test_ingestion_indexing.py` | New unit tests |

## Key decisions (see `01-plan.md` for the full list, Q1 to Q7)
- Chunks are the text of record; the vector and keyword indexes hold ids and vectors or tokens only.
- Context header (`title | section | label`) is embedded and keyword-indexed, never shown or quoted.
- A document is `ready` only after chunks, vectors and keywords are written.
- Embedding model is stored per vector; a startup check warns on mismatch.

## Deviations from plan
- Continued tables: the plan asked for provenance across the page break. Implemented and tested
  (`test_a_table_that_continues_on_the_next_page_keeps_both_pages_in_every_chunk`).
- Integration fixture `FakeEmbedder` made 1024-dim (was 32-dim from the raw digest). Fixed in `tests/fakes.py`.

## Fix loops
- Loop 1: mypy `ProcessNextJob` missing arguments in integration tests; updated call sites.
- Loop 2: shared contract mypy error (`Callable[[UUID, list[UUID]]]`); changed to `Sequence[UUID]`.
- Loop 3: ruff format on `test_ingestion_indexing.py`.

## Follow-ups (out of scope)
- Pin GitHub Actions to commit SHAs (semgrep finding in unchanged `.github/workflows/ai-gates.yml`; see `04-security-report.md`).
- Milvus `VectorIndex` adapter (phase 7) must pass `check_vector_index_contract`.
