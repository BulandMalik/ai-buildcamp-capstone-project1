# Plan: Phase 3 – Structure-aware chunking, embedding, and indexing

- Run ID: 20261205-phase3-chunking-indexing
- Branch: feat/phase3-4-chunking-assistant
- Status: APPROVED (by bulandmalik via pre-approval, 2026-12-05)

## Goal
The worker chunks cleaned document elements structurally with context headers, prose overlap, and table header/group-row repetition, embeds them via an OpenAI-compatible embedder, and stores chunks, HNSW vectors, and full-text tokens in Postgres (`pgvector` + `tsvector`) so `SearchPassages` retrieves hybrid passages once a document reaches `ready`.

## Non-goals
- Phase 2b: figure enrichment at ingestion (`PdfiumRenderer`, `OpenAICompatImageDescriber`, `figure_descriptions` cache table).
- Phase 4: `LangGraphAssistant` container wiring, `ListDocuments` catalog adapter, `AskQuestion` workflow, `POST /api/chat` SSE, `scripts/eval.py`, Langfuse eval sync.
- Phase 7: `MilvusVectorIndex` / `FAISS` / `Qdrant` adapters, neighbour-chunk expansion, reranker, vector rebuild CLI.
- No new bounded contexts, domain events, or frontend changes.

## Open questions
- Q1 **Phase 2b `FigureDescription` dependency**: Phase 2b has not run yet. **Decision (default):** Keep `ImageDescriber` ingestion out of scope; have `chunk_elements()` accept optional `figure_descriptions: Mapping[int, FigureDescription] | None = None` so figure+caption chunks work now and `VISION_MODEL` figure-description chunks are unit-tested and ready for Phase 2b.
- Q2 **Startup `embedding_model` mismatch behavior**: Crash on mismatch vs log and continue? **Decision (default):** Add `embedding_models() -> set[str]` to `VectorIndex` and run `check_embedding_model()` in API lifespan and worker startup (after migrations and `pool.open()`), logging an `ERROR` with mismatched model names rather than crashing into a restart loop that blocks deleting/re-uploading via the API.
- Q3 **Keyword query tokenization (`PgKeywordIndex`)**: `plainto_tsquery` ANDs English stopwords (`what`, `is`, `the`), causing zero hits on terse table chunks. **Decision (default):** Extract `'simple'` lexemes via `to_tsvector('simple', query)`, drop ~30 common question stopwords when non-stopwords remain, and OR distinct `quote_literal` lexemes into `to_tsquery('simple', ...)` ranked by `ts_rank_cd`.
- Q4 **Context header & `CHUNK_MAX_CHARS` budget**: How `title | section_path | label` interacts with `max_chars` and group rows. **Decision (default):** Title = `part_family or filename`; header joins non-empty `[title, " > ".join(section_path), label]` with `" | "` (appending `" | " + group_name` for table group rows so prefix checks match); size chunk bodies so `len(embed_text) <= chunk_max_chars` (except single oversized table rows, logged at `WARNING`).
- Q5 **Sending `dimensions=1024`**: Azure deployments default to `"embedding"` (not `"text-embedding-3-small"`), while Ollama models like `qwen3-embedding:0.6b` may reject `dimensions`. **Decision (default):** `OpenAICompatEmbedder` takes `send_dimensions: bool | None = None` (default `"text-embedding-3" in model`); `bootstrap` passes `True` for `text-embedding-3` models or `AZURE_OPENAI`, `False` otherwise, and validates every vector has length `dimension`.
- Q6 **Unimplemented `PROCUREMENT_VECTOR_STORE` values**: **Decision (default):** `container.py` raises `UnsupportedVectorStoreError` for `milvus`/`faiss`/`qdrant` until Phase 7 (like `UnsupportedOcrEngineError`), and rejects `embedding_dim != 1024` with `pgvector`.
- Q7 **Integration test `search_path` for pgvector**: `db/init/00-extensions.sql` installs `vector` in `public`. **Decision (default):** Update throwaway schema `search_path` in `tests/integration/conftest.py` and `test_api_flow.py` to `{schema},public`.

## Context (existing code to reuse)
- `backend/src/procurement_app/library/domain/models.py`: `Chunk`, `Element`, `ElementKind`, `TableData` (already renders pipe markdown + `Notes` column), `FigureDescription.to_text()`.
- `backend/src/procurement_app/library/domain/parsing.py`: `merge_continued_tables`, `attach_footnotes`, `drop_page_furniture`; `docling/translate.py` `label_of()`.
- `backend/src/procurement_app/library/application/ports.py`: `Embedder`, `ChunkRepository`, `VectorIndex`, `KeywordIndex`, `DocumentGoneError`.
- `backend/src/procurement_app/library/application/ingestion.py` & `published.py`: `ProcessNextJob`, `SearchPassages` (already checks `doc.is_searchable` and runs RRF).
- `backend/src/procurement_app/library/adapters/outbound/postgres/{sql.py,elements.py}` & `domain/element_json.py`: `sql()`, `provenance_to_json`/`provenance_from_json`, transaction/FK patterns.
- `backend/src/procurement_app/bootstrap/{model_endpoints.py,settings.py,container.py,main.py,worker.py}`: `resolve_endpoint()`, `Settings` (`chunk_max_chars`, `chunk_overlap_chars`, `embedding_*`, `retrieval_candidates`), lifespan/worker startup.
- `backend/src/procurement_app/shared/kpis.py`: `INGEST_STAGE_RUNS/DURATION`, `MODEL_CALLS/DURATION/TOKENS`, `VECTOR_OPS` already declared.
- `backend/tests/fakes.py` & `tests/unit/library/test_sql_comment_usage.py`: fakes, static conformance checks, SQL AST guard.

## Design
**Domain (`library/domain/chunking.py`)**: Pure `chunk_elements(document_id, title, elements, *, max_chars=1200, overlap_chars=200, figure_descriptions=None, new_id=uuid4) -> list[Chunk]` (stdlib + `shared` + `library.domain` only):
- `HEADING` flushes buffered prose and acts as a section boundary (never emitted as a chunk); `PAGE_FURNITURE` is ignored; `section_path` or `ContentSource` changes also flush prose.
- `CAPTION` elements pair with an adjacent `TABLE` or `FIGURE` in the same section (preferring matching `label_of`); unpaired captions stay in prose.
- **Prose (`TEXT`, `LIST_ITEM`, `FORMULA`, `FOOTNOTE`, orphan `CAPTION`)**: split into sentences (`(?<![Rev|Fig|No|Min|Typ|Max])[.!?]\s+|\n+`; oversized single sentence falls back to word/char split so `embed_text <= max_chars`), merge up to budget, and start the next chunk in the same section with trailing whole sentences up to `overlap_chars` (never across sections, always advancing).
- **Tables (`TABLE`)**: never overlap data rows; detect group/section banner rows (`width >= 2`, all cells equal non-empty or col-0-only without notes), normalize to `(group, "", ...)`, and flush before starting a new group. Each chunk repeats caption/label + `header_rows` + active group row + whole rows (+ aligned `row_notes`) via `TableData.to_markdown()`, inheriting `element.provenance` (spanning both pages on continued tables). If a single row exceeds `max_chars`, log a warning and emit it whole.
- **Figures (`FIGURE`)**: emit one chunk from paired caption + `element.text`, plus one `ContentSource.VISION_MODEL` chunk (`desc.to_text(element.label)`) when `figure_descriptions` has an entry for that element index.
- Contiguous `ordinal` (`0..N-1`); `embed_text = f"{header}\n{text}"` where `header` joins `[title, " > ".join(section_path), label]` (plus active group name).

**Ports & Fakes (`ports.py`, `tests/fakes.py`)**: Add `embedding_models() -> set[str]` to `VectorIndex`. Fix `FakeVectorIndex.upsert` to delete the document's prior vectors first (idempotency) and use cosine similarity in `search`, matching the contract test.

**Embedder (`library/adapters/outbound/openai_compat/embedder.py`, `bootstrap/model_endpoints.py`)**: `OpenAICompatEmbedder` wraps an injected `openai.OpenAI` client (built in `bootstrap` with `timeout=settings.model_timeout_s`, `max_retries=3` for 429/transient backoff), batches `embed_documents` by 64 (`[]` -> `[]`), passes `dimensions=dimension` when `send_dimensions` is True, sorts `resp.data` by `.index`, validates vector count and length, records `MODEL_CALLS`/`MODEL_DURATION`/`MODEL_TOKENS` (`role="embedding", direction="input"`), and ensures the API key never appears in logs or raised exception messages. Declare `"openai>=3.0"` (already `3.61.0` in `uv.lock`) in `backend/pyproject.toml`.

**Postgres Storage (`db/migrations/0003_chunks_vectors.sql`, `postgres/chunks.py`, `postgres/keywords.py`, `pgvector/vector_index.py`)**:
- `0003`: `chunks` (`id, document_id fk cascade, ordinal, kind, source, text, embed_text, section_path, provenance, tsv generated always as to_tsvector('simple', embed_text) stored`, indexes `(document_id, ordinal)` and `GIN(tsv)`); `chunk_vectors` (`chunk_id pk fk cascade, document_id fk cascade, embedding vector(1024), embedding_model`, indexes `HNSW(embedding vector_cosine_ops)` and `(document_id)`).
- `PgChunkRepository`: transactional delete+insert in `replace` (maps `ForeignKeyViolation` to `DocumentGoneError`), `get_many` preserving requested ID order via `provenance_from_json`, `delete_document`.
- `PgVectorIndex`: passes vectors as validated finite `[...]` strings cast to `%s::vector` (works with any `ConnectionPool` without requiring `register_vector`), transactional delete+insert in `upsert` (`DocumentGoneError` on FK violation), cosine search filtered by `document_id = ANY(%s::uuid[])`, `delete_document`, `embedding_models()`, wrapped in `measured(VECTOR_OPS, store="pgvector", op=...)`.
- `PgKeywordIndex`: `index()`/`delete_document()` rely on `chunks.tsv` (no-op); `search()` builds punctuation-safe OR `tsquery('simple', ...)` ranked with `ts_rank_cd`. All SQL through `sql()`.

**Pipeline & Wiring (`ingestion.py`, `published.py`, `container.py`, `main.py`, `worker.py`)**: `ProcessNextJob` runs `chunk` -> `embed` -> `index` (`chunks.replace`, `vectors.upsert`, `keywords.index`) with `measured(INGEST_STAGE_RUNS/DURATION)` before `mark_ready()`; `SearchPassages` and `check_embedding_model` exposed on `LibraryModule`; `main.py` lifespan and `worker.py` run `check_embedding_model()`.

Rejected: in-process custom retry loop duplicating `openai` SDK backoff; `register_vector` pool hook that breaks pools built without it; splitting `table_data` into a separate `chunk_rows` table (unnecessary complexity when `TableData.to_markdown()` already renders row slices).

## Steps
1. **Migration & config** - files: `db/migrations/0003_chunks_vectors.sql`, `backend/pyproject.toml`, `tests/integration/conftest.py`, `tests/integration/test_api_flow.py` - verify: `uv lock --check`, migration integration tests.
2. **Domain chunker** - files: `library/domain/chunking.py`, `tests/unit/library/test_chunking.py` - verify: unit tests for table group rows, continued-table multi-page provenance, prose overlap, section boundaries, oversized rows, figure + `FigureDescription` chunks.
3. **Ports, fakes & shared VectorIndex contract** - files: `library/application/ports.py`, `tests/fakes.py`, `tests/vector_index_contract.py`, `tests/unit/library/test_vector_index_contract.py`, `tests/unit/test_fakes.py` - verify: `mypy .`, unit contract tests pass on `FakeVectorIndex`.
4. **OpenAI-compatible embedder** - files: `library/adapters/outbound/openai_compat/{__init__.py,embedder.py}`, `bootstrap/model_endpoints.py`, `tests/unit/library/test_embedder.py` - verify: fake HTTP server tests (batching 64, `.index` ordering, `dimensions=1024`, 429 retry, timeout, key redaction, KPIs).
5. **Postgres adapters** - files: `library/adapters/outbound/postgres/{chunks.py,keywords.py}`, `library/adapters/outbound/pgvector/{__init__.py,vector_index.py}`, `tests/unit/library/test_sql_comment_usage.py`, `tests/integration/{test_pg_adapters.py,test_pg_vector_index.py}` - verify: AST SQL check passes; integration tests (contract, `PgChunkRepository`, `PgKeywordIndex`, `RecordingCursor`, cascade).
6. **Ingestion, wiring & mismatch check** - files: `library/application/{ingestion.py,published.py}`, `bootstrap/{container.py,main.py,worker.py}`, `tests/unit/{test_wiring.py,library/test_ingestion*.py}`, `tests/docling/conftest.py` - verify: unit & integration end-to-end flow + mismatch check tests.
7. **Docs & gates** - files: `docs/codebase-guide.md`, `docs/verify/phase-3.md`, `db/migrations/README.md` - verify: `make ai-test`, `make ai-check`, `make ai-security`, `make test-integration` (with Postgres).

## Acceptance criteria
- [ ] AC1: Multi-page/multi-group tables (e.g. Table 2 across pages 3-4) produce multiple row-group chunks, each containing the table header row and its active group row (e.g. `Holdover`), with no data rows repeated across chunks.
- [ ] AC2: A chunk from a continued table spanning a page break carries `provenance` covering both pages.
- [ ] AC3: Every chunk's `embed_text` starts with `document title | section path | label` (omitting empty segments cleanly), while `chunk.text` omits the header prefix.
- [ ] AC4: Consecutive prose chunks in the same section overlap by at most `CHUNK_OVERLAP_CHARS` cut at a sentence boundary; no chunk crosses a section boundary; headings do not become chunks; figure elements + optional `FigureDescription` produce text/caption and `VISION_MODEL` chunks.
- [ ] AC5: No chunk exceeds `CHUNK_MAX_CHARS` except a single oversized table row, which is kept intact and logged at `WARNING`; oversized prose sentences still split within `CHUNK_MAX_CHARS`.
- [ ] AC6: `PgVectorIndex` and `FakeVectorIndex` both pass the shared `VectorIndex` contract test (filter by `document_ids`, self-hit search, `delete_document`, idempotent re-upsert, mismatched lengths error).
- [ ] AC7: `PgChunkRepository` and `PgKeywordIndex` (`simple`, punctuation-safe, exact part numbers & Unicode units `µA`/`Ω`/`θ`) hydrate `SearchPassages` hybrid RRF in Postgres; re-indexing is idempotent and a document is searchable only after chunks, vectors, and keywords are written and status reaches `ready`.
- [ ] AC8: `OpenAICompatEmbedder` passes fake OpenAI HTTP server tests (64-item batches, `dimensions=1024` toggle, 429 retry/backoff, timeout, vector length validation); API keys never appear in logs or exception messages.
- [ ] AC9: `chunk_vectors.embedding_model` is persisted and `check_embedding_model` detects mismatches at API/worker startup (`ERROR` logged, mismatched models returned).
- [ ] AC10: KPIs (`ingestion.stage.*` for `chunk`/`embed`/`index`, `model.*` for `embedding`, `vector_index.ops`) asserted with `RecordingTelemetry`; all new SQL goes through `sql()`; `make ai-test` and `make ai-check` pass with >=80% coverage.

## Edge cases and risks
- Empty/nil input: 0 elements -> 0 chunks, `embed_documents([])` skipped, old vectors/chunks cleared, doc still `ready`; empty query or `document_ids=[]` -> `[]`; punctuation-only keyword query -> `[]`.
- Concurrency: deletion mid-indexing raises `DocumentGoneError` (`chunks`/`chunk_vectors` FK), completing the job without recreating the row; single worker prevents parallel upsert races for one document.
- DB migration & rollback: `0003` is forward-only and additive; rollback via backup/`make unsetup ARGS=--volumes`; integration tests need `vector` extension in `public` (`search_path={schema},public`).
- Backwards compatibility: existing `ready` documents from Phases 1-2 have no chunks until re-uploaded/requeued; `ProcessNextJob` test helpers updated for new required ports.
- AuthZ / Secrets / Limits: no auth (127.0.0.1); API keys wrapped in `SecretStr` until `OpenAI` client creation and scrubbed from exceptions; 429s bounded by SDK retries + `model_timeout_s`; Postgres must have `pgvector` (`make dev-db`) for integration tests (unit gate needs no DB/network).
