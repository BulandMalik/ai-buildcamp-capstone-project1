# Verify Phase 3: chunking, embeddings and the search indexes

How to check, by hand, that Phase 3 works: a document is split into chunks, the chunks are embedded
and stored in pgvector and in a keyword index, and the document becomes `ready` only then. There is
no UI for this phase, so every check is an API call (`curl`), a SQL query against Postgres, or a line
in the worker log. Each step says what to run and what you should see. The acceptance criteria (AC1 to
AC10) come from
[`.ai/runs/20261205-phase3-chunking-indexing/01-plan.md`](../../.ai/runs/20261205-phase3-chunking-indexing/01-plan.md).
Phase 1 ([verify/phase-1.md](phase-1.md)) and Phase 2 ([verify/phase-2.md](phase-2.md)) must still
pass. **Read "Known issues" first:** on the reference run, Phase 2's symbol-font check (AC6) failed on
the real ESD5581 file, and that affects search for units.

Run every command from the repo root.

> **Reference run:** the outputs in this guide come from one run on 6 Dec 2026 (macOS, Docker
> Desktop, Azure OpenAI). Numbers are from that run and will differ on another machine or document.
> Where a step has not been seen on the reference run, it says so.

## What you need

- Docker Desktop running, and `.env` and `backend/.env` created by `make setup`. The API and worker
  read `backend/.env`. Its Azure deployment names must match your Azure resource:
  `PROCUREMENT_EMBEDDING_MODEL` is the embedding deployment (the reference run used
  `text-embedding-3-large`), and `PROCUREMENT_CHAT_MODEL` / `PROCUREMENT_VISION_MODEL` are the chat
  deployments (needed for Phase 4, see [verify/phase-4.md](phase-4.md)).
- Port 8080 is used by many local projects. If `make up` fails with `Bind for 127.0.0.1:8080 failed`,
  choose another port with `WEB_PORT` (the reference run used 8081):
  `WEB_PORT=8081 docker compose up -d`. Then use `http://localhost:8081/api` as `BASE` below.
- Two fixtures from `backend/tests/fixtures/`: `esd5581-rev10.pdf` (9 pages, used for the expected
  values) and `pds3200.pdf` (used in Part G). `sit7101.pdf` is not in the repo.
- The first `make up` builds the images. On the reference run the worker image build took about
  11 minutes. Later starts are quick.

Set these once in your shell:

```bash
export PDF="backend/tests/fixtures/esd5581-rev10.pdf"
export BASE="http://localhost:8081/api"      # your WEB_PORT

# Run SQL in the stack's database. Usage: psqlx <<SQL ... SQL   (shell variables like $ID expand)
psqlx() { docker exec -i procurement-app-db-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -P pager=off'; }
```

`psqlx` is the same helper as in [verify/phase-2.md](phase-2.md): a shell function that runs `psql`
inside the `procurement-app-db-1` container. It is defined only in the terminal where you ran the
`export`/`psqlx()` lines. `echo "SELECT 1;" | psqlx` should print `1`.

## Part A: start the stack and check the migration

```bash
WEB_PORT=8081 docker compose up -d      # or: make up (if port 8080 is free)
docker compose ps
curl -s -o /dev/null -w "%{http_code}\n" "$BASE/health"   # expect 200
```

Expected: `db` (healthy), `api` (healthy), `worker` (running), `web` (running). The worker runs the
migrations at start-up.

```bash
psqlx <<'SQL'
SELECT filename FROM schema_migrations ORDER BY filename;
\d chunks
\d chunk_vectors
SELECT indexname FROM pg_indexes WHERE tablename IN ('chunks', 'chunk_vectors') ORDER BY indexname;
SQL
```

Expected:

- `schema_migrations`: `0001_documents_jobs.sql`, `0002_parsing.sql`, `0003_chunks_vectors.sql`.
- The worker log says `applied migration 0003_chunks_vectors.sql` (`docker compose logs worker | grep migration`).
- `\d chunks`: `id`, `document_id` (foreign key with `ON DELETE CASCADE`), `ordinal`, `kind`, `source`,
  `text`, `embed_text`, `section_path`, `provenance` (`jsonb`), and a generated `tsv` column.
- `\d chunk_vectors`: `chunk_id` (primary key, foreign key to `chunks`), `document_id`, `embedding`
  (`vector(1024)`), `embedding_model` (`text`).
- The index list (reference run): `chunk_vectors_document_idx`, `chunk_vectors_embedding_idx`,
  `chunk_vectors_pkey`, `chunks_document_idx`, `chunks_pkey`, `chunks_tsv_idx`.

## Part B: upload and watch the document index (AC7, AC10)

Upload, keep the id, and poll until it finishes:

```bash
export ID=$(curl -s -F "file=@$PDF;type=application/pdf" "$BASE/documents" | python3 -c 'import sys,json; print(json.load(sys.stdin)["id"])')
echo "$ID"

while :; do
  s=$(curl -s "$BASE/documents/$ID" | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d["status"], d["progress"], "pages:", d["page_count"], "error:", d["error"])')
  echo "$s"
  case "$s" in ready*|failed*) break;; esac
  sleep 3
done
```

Expected: `queued`, then `parsing` with `progress` (`{'pages_done': n, 'pages_total': 9}`), then
**`indexing`**, then `ready`. A document is never `ready` before its chunks, vectors and keyword
tokens are written.

Reference run (ESD5581 Rev 10, 9 pages): `ready` after about 68 seconds. The stage durations from the
worker KPIs were: parse 57.5 s, chunk under 0.01 s, embed 6.1 s (two embedding calls), index 0.14 s.

If the status stays `queued`, the worker is not running (`docker compose ps`,
`docker compose logs worker`). If it ends `failed`, read `error` and the worker log; the exception
text is only in the log and in `jobs.last_error`.

## Part C: what the chunks look like (AC1 to AC5)

### C1. Summary by kind and source

```bash
psqlx <<SQL
SELECT kind, source, count(*) AS chunks, round(avg(length(text))) AS avg_chars, max(length(text)) AS max_chars
FROM chunks WHERE document_id = '$ID' GROUP BY kind, source ORDER BY kind, source;
SELECT count(*) AS chunks, count(DISTINCT ordinal) AS distinct_ordinals, min(ordinal) AS first, max(ordinal) AS last
FROM chunks WHERE document_id = '$ID';
SQL
```

Reference run (70 chunks):

| kind | source | chunks | max chars |
|---|---|---|---|
| caption | text_layer | 2 | 32 |
| figure | ocr | 11 | 184 |
| figure | text_layer | 17 | 252 |
| footnote | text_layer | 1 | 82 |
| list_item | ocr | 4 | 164 |
| list_item | text_layer | 2 | 224 |
| table | ocr | 2 | 431 |
| table | text_layer | 8 | 936 |
| text | ocr | 1 | 11 |
| text | text_layer | 22 | 1059 |

The second query: `chunks` 70, `distinct_ordinals` 70, `first` 0, `last` 69. Reading order has no gaps and
no repeats.

The `ocr` rows come from the parser's OCR (see Known issues). They are not an error by themselves.

### C2. The context header is in `embed_text`, not in `text` (AC3)

```bash
psqlx <<SQL
SELECT ordinal, kind, left(replace(embed_text, E'\n', ' '), 90) AS embed_text, left(replace(text, E'\n', ' '), 60) AS text
FROM chunks WHERE document_id = '$ID' ORDER BY ordinal LIMIT 4;
SELECT count(*) AS text_starting_with_header FROM chunks WHERE document_id = '$ID' AND text LIKE 'ESD5581 |%';
SELECT count(*) AS embed_text_with_header FROM chunks WHERE document_id = '$ID' AND embed_text LIKE 'ESD5581%';
SQL
```

Expected: `embed_text` starts with the title, then `|` and the section path, then the text (reference
run: `ESD5581 | Features Low Clamping Voltage Small Body Outline ...`). `text` (what users see and what
citations quote) has no header. Reference run: `text_starting_with_header` is `0`; `embed_text_with_header`
(starts with `ESD5581`) is `70`.
One chunk (the logo figure, ordinal 0) has no section or label, so its header is only `ESD5581`
followed by the text (`ESD5581 onsemi. TM`). Empty header parts are left out, as designed.

### C3. Chunk sizes (AC5)

```bash
psqlx <<SQL
SELECT max(length(text)) AS max_text, max(length(embed_text)) AS max_embed,
       count(*) FILTER (WHERE length(text) > 1200) AS over_budget
FROM chunks WHERE document_id = '$ID';
SQL
```

Expected: `over_budget` is `0` with the default `PROCUREMENT_CHUNK_MAX_CHARS=1200`. Reference run:
`max_text` 1059, `max_embed` 1101. The only allowed exception is one table row longer than the budget,
which is kept whole and logged at `WARNING`.

### C4. Overlap, and a table or text chunk across pages (AC2, AC4)

```bash
psqlx <<SQL
SELECT ordinal, kind,
       (SELECT string_agg(DISTINCT p->>'page', ',' ORDER BY p->>'page') FROM jsonb_array_elements(provenance) p) AS pages,
       left(replace(text, E'\n', ' '), 60) AS text
FROM chunks WHERE document_id = '$ID'
  AND (SELECT count(DISTINCT p->>'page') FROM jsonb_array_elements(provenance) p) > 1
ORDER BY ordinal;
SQL
```

Expected: chunks that cross a page break list both pages in `pages`. Reference run: ordinal 32 (`table`,
pages `4,5`) and ordinal 66 (`text`, pages `8,9`).

Overlap between consecutive prose chunks in the same section is covered by unit tests
(`test_prose_chunks_overlap_by_whole_sentences_up_to_the_overlap_budget`), not by this live check.

### C5. Table chunks (AC1)

```bash
psqlx <<SQL
SELECT ordinal, left(replace(text, E'\n', ' '), 110) AS table_starts_with
FROM chunks WHERE document_id = '$ID' AND kind = 'table' ORDER BY ordinal;
SQL
```

Expected: every table chunk starts with a header row (`| ... | --- |` as the parser produced it). A
table split into several row-group chunks repeats its header and group row in each one. Reference run:
10 table chunks. Some tables start with an **empty** first row in the parser output (ordinals 14, 49 and
63). That comes from the parse, not the chunker. The multi-group case (AC1) is covered by unit tests
(`test_a_table_is_split_by_group_and_repeats_header_and_group_row`).

## Part D: vectors and the embedding model (AC8, AC9)

```bash
psqlx <<SQL
SELECT count(*) AS vectors, count(DISTINCT embedding_model) AS models, min(embedding_model) AS model,
       min(vector_dims(embedding)) AS dims_min, max(vector_dims(embedding)) AS dims_max
FROM chunk_vectors WHERE document_id = '$ID';
SELECT count(*) AS chunks_without_vector FROM chunks c
WHERE c.document_id = '$ID' AND NOT EXISTS (SELECT 1 FROM chunk_vectors v WHERE v.chunk_id = c.id);
SQL
```

Expected: `vectors` equals the chunk count (70), one `model` (the embedding deployment name; reference
run `text-embedding-3-large`), `dims` 1024 (both min and max), and `chunks_without_vector` 0.

Embedding calls and tokens, from the worker log:

```bash
docker compose logs worker 2>&1 | grep -E '"kpi": "procurement.model' | python3 -c '
import sys, json
for line in sys.stdin:
    d = json.loads(line.split("| ", 1)[-1])
    print(d["kpi"], d["value"], d.get("labels"))' | tail -6
```

Reference run, the ESD5581 ingestion: two `procurement.model.calls` with `role: embedding` (one batch of 64
chunks and one of 6), and `procurement.model.tokens` with `direction: input` (5041 and 693). Batches of 64
are the rule in `OpenAICompatEmbedder`. The tail above also shows the PDS3200 run that came later (3468
tokens, one batch of 42 chunks).

The start-up check compares the stored model with the configured one. A mismatch is logged at `ERROR`.
To look for one: `docker compose logs api worker | grep -i "embedding model"`. The reference run had no
mismatch message, and every stored vector came from the configured model.

## Part E: keyword search (AC7)

The keyword index uses the `simple` configuration, so part numbers, units and symbols are kept as
written (no stemming). This query shows what the index can find for this document:

```bash
psqlx <<SQL
SELECT q, (SELECT count(*) FROM chunks WHERE document_id = '$ID' AND tsv @@ plainto_tsquery('simple', q)) AS chunks
FROM (VALUES ('ESD5581'), ('8/20'), ('lead'), ('µA'), ('Ω')) AS v(q);
SQL
```

Reference run: `ESD5581` 70, `8/20` 3, `lead` 1, `µA` **0**, `Ω` **0**.

`µA` and `Ω` should be found on page 2 of this document (`IR max 0.1 µA`, `RDYN 0.22 Ω`). They are not
found because the parsed text does not contain them (Known issues, item 1). The index itself works:
`SELECT to_tsvector('simple', 'RθJA 0.22 Ω 8/20 µs')` gives the tokens `'rθja'`, `'0.22'`, `'ω'`, `'8/20'`
and `'µs'`. The integration tests for the index (`test_keyword_search_finds_part_numbers_units_and_symbols`)
use the correct text and pass.

Searchable only when `ready` (AC7): covered by the unit test
`test_search_finds_the_document_only_once_it_is_ready`. It cannot be seen by hand, because a document
takes about a minute to index.

## Part F: the indexes stay in step with the document (AC7)

Upload the second fixture and wait for it:

```bash
export P2=$(curl -s -F "file=@backend/tests/fixtures/pds3200.pdf;type=application/pdf" "$BASE/documents" | python3 -c 'import sys,json; print(json.load(sys.stdin)["id"])')
while :; do
  s=$(curl -s "$BASE/documents/$P2" | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d["status"], d["error"])')
  case "$s" in ready*|failed*) echo "$s"; break;; esac; sleep 5
done
psqlx <<SQL
SELECT count(*) AS chunks FROM chunks WHERE document_id = '$P2';
SELECT count(*) AS vectors FROM chunk_vectors WHERE document_id = '$P2';
SQL
```

Reference run: `ready None` after about 50 seconds, 42 chunks, 42 vectors.

Delete it and check that nothing is left behind (cascade):

```bash
curl -s -o /dev/null -w "HTTP %{http_code}\n" -X DELETE "$BASE/documents/$P2"    # expect 204
psqlx <<SQL
SELECT (SELECT count(*) FROM chunks       WHERE document_id = '$P2') AS chunks,
       (SELECT count(*) FROM chunk_vectors WHERE document_id = '$P2') AS vectors,
       (SELECT count(*) FROM elements      WHERE document_id = '$P2') AS elements,
       (SELECT count(*) FROM documents     WHERE id = '$P2')          AS documents;
SQL
```

Expected: `0`, `0`, `0`, `0`. Reference run: exactly that.

Re-indexing the same document replaces its chunks and vectors rather than adding to them (unit test
`test_indexing_the_same_document_again_replaces_instead_of_adding`).

## Part G: logs and KPIs (AC10)

```bash
docker compose logs worker 2>&1 | grep -E '"kpi": "procurement\.(ingestion|vector_index|jobs)' | tail -12
```

Expected KPI names and labels (reference run):

| KPI | Labels seen |
|---|---|
| `procurement.ingestion.stage.runs` | `stage` = `parse`, `chunk`, `embed`, `index`; `outcome` = `success` |
| `procurement.ingestion.stage.duration` | `stage` |
| `procurement.model.calls` | `provider` = `azure_openai`, `role` = `embedding`, `outcome` |
| `procurement.model.duration` / `procurement.model.tokens` | `provider`, `role`, and `direction` for tokens |
| `procurement.vector_index.ops` | `store` = `pgvector`, `op` = `upsert`, `outcome` |
| `procurement.jobs` | `kind` = `ingest`, `outcome` |

No document id, file name or text appears in a label.

The job's `app_tid` is on every worker log line of that ingestion:

```bash
psqlx <<SQL
SELECT app_tid FROM jobs WHERE document_id = '$ID';
SQL
docker compose logs worker 2>&1 | grep "<app_tid from above>" | cut -c1-160 | tail -5
```

Expected: the parse, chunk, embed and index log lines carry the same `app_tid`. The reference run
showed `ingesting document ...`, `parsing finished: 9 pages`, and `document <id>: indexed 70 chunks`.

## Part H: automated gates

With the stack stopped (`make down`), and `make dev-db` running:

```bash
make ai-test          # lint, types, unit tests, 80% coverage gate (no Docker needed)
make ai-check         # generated agent files are up to date
make dev-db           # Postgres 17 + pgvector on localhost:5432 (stop the stack first)
scripts/with-dev-env.sh uv run python -m pytest -m integration -q -p no:cacheprovider
docker stop procurement-dev-db
```

`make test-integration` runs `uv run pytest`. On the reference machine that picked up a different
Python than the project's `.venv`, so the explicit `uv run python -m pytest` form above is the one that
was run.

Reference run:

- `make ai-test`: 603 unit tests passed, coverage 91.04% (gate 80%), ruff, mypy, frontend type check and
  6 frontend tests passed.
- `make ai-check`: passed.
- Integration against Postgres 17 with pgvector: 40 passed, including the shared `VectorIndex`
  contract against pgvector and the keyword-index tests.

Do not run `make dev-db` while the stack is up: both use Postgres volumes on the same machine. Stop one
before starting the other.

## Known issues (reference run)

1. **Symbol-font units are wrong in the parsed text (Phase 2, AC6).** On page 2 of
   `esd5581-rev10.pdf` the parser stores `Reverse Leakage Current | IR | VRWM = 5 V | ... | 0.1 mA` and
   `tP = 8/20 ms`. The datasheet says `0.1 µA` and `8/20 µs`. `RθJA` does not appear in any parsed
   element. The golden set `docs/eval/golden-esd5581.yaml` calls this exact error out: an answer of
   `0.1 mA` is wrong by 1000x.
   The `remap_symbol` step exists, but it did not change these characters on this run. The Phase 2
   report marked this check "not verified in sandbox, needs host run"; this run is the first real
   observation. Phase 3 does not change the parser (the only parse-path change is indexing after parsing),
   so this is a Phase 2 defect. It needs its own fix (follow-up), and until then `µA`, `µs` and `Ω`
   searches miss, and `make eval` answers about these values will fail.
2. **OCR is on by default, so `ocr` rows appear for ESD5581.** The worker log says
   `parsing started (ocr=True, engine=rapidocr)`. 29 of the 146 stored elements have `source = ocr`
   (figure labels, headings and some list items on raster content). Docling also logged
   `RapidOCR returned empty result!` as a warning. The Phase 2 guide says ESD5581 has no `ocr` rows in
   `auto`; that statement does not match this run and should be corrected.
3. **Port 8080** was taken by another local project on the reference machine. Use `WEB_PORT` (Part A).

## Checklist

| AC | What it means | Status on the reference run |
|---|---|---|
| AC1 | Multi-group tables repeat header and group row, no data row repeated | Unit tests pass. Live: table chunks start with their header row (C5). Multi-group split not seen live on this file |
| AC2 | Continued table keeps provenance over both pages | Live: chunks 32 (pages 4,5) and 66 (pages 8,9) (C4) |
| AC3 | `embed_text` has the header, `text` does not | Live: C2 (70 of 70 headers in `embed_text`, 0 in `text`) |
| AC4 | Sentence overlap, no section crossing, headings not chunks, figure chunks | Unit tests pass. Live: figure chunks present (C1) |
| AC5 | No chunk over `CHUNK_MAX_CHARS` except one oversized row | Live: `over_budget` 0 (C3) |
| AC6 | Pgvector and fake pass the shared vector-index contract | Integration tests pass (40 passed) |
| AC7 | Keyword search for part numbers and units; idempotent; searchable only when `ready` | Live: part numbers found (E). **Units `µA` and `Ω` not found** (Known issue 1). Re-index and `ready` ordering: unit tests |
| AC8 | Embedder: batches of 64, `dimensions` toggle, 429 retry, timeout, length check, no key in logs | Unit tests with a fake HTTP transport pass. Live: two batches, tokens logged (D) |
| AC9 | Model stored per vector; startup check detects a mismatch | Live: `text-embedding-3-large` stored for all 70 vectors (D). Mismatch path: unit test |
| AC10 | KPIs recorded; SQL through `sql()`; coverage 80% or more | Live: KPI names and labels (G). `make ai-test` 91.04% |

## Troubleshooting

- **`Bind for 127.0.0.1:8080 failed: port is already allocated`:** another project uses the port. Use
  `WEB_PORT` (Part A).
- **Status stays `queued`:** the worker is not running or is still loading models. Check
  `docker compose ps` and `docker compose logs worker`.
- **`failed` after parsing, during `indexing`:** the embedding deployment is wrong or unavailable. The
  exception is in the worker log (`docker compose logs worker | grep -i embedd`). Check
  `PROCUREMENT_EMBEDDING_MODEL` in `backend/.env` against your Azure deployment names, then
  `docker compose up -d --force-recreate worker` and upload again (a duplicate upload returns the old
  row and does not re-index).
- **Old documents are `ready` but have no chunks:** they were uploaded before Phase 3, so they were never
  indexed. Delete them and upload again.
- **`ERROR` about an embedding model mismatch at start-up:** the vectors were written by a different
  embedding model than the configured one. Re-index the documents (delete and upload) or set the model back.
- **Units (`µA`, `µs`, `Ω`) do not match in search:** see Known issue 1. This is the parser, not the index.
