# Verify Phase 2: parsing with Docling (API and table checks)

How to check, by hand, that Phase 2 works. There is no UI for this phase, so every check is an
API call (`curl`) or a SQL query against Postgres. Each step says what to run and what you should
see. The acceptance criteria (AC1 to AC14) come from
[`.ai/runs/20261204-phase2-docling-parser/01-plan.md`](../../.ai/runs/20261204-phase2-docling-parser/01-plan.md).
Phase 1 ([verify/phase-1.md](phase-1.md)) must still pass.

Run every command from the repo root.

## What you need

- Docker Desktop running, and `.env` and `backend/.env` created by `make setup`.
- A PDF to upload. This guide uses the fixture `backend/tests/fixtures/esd5581-rev10.pdf`
  (onsemi ESD5581 Rev. 10), because the expected values in Parts D to F are written for it. Any
  other datasheet works for the structure checks (the numbers differ).
  The other fixtures are listed in `backend/tests/fixtures/README.md`. `sit7101.pdf` is not in
  the repo: download it first if you want AC1.
- Phase 2 does not call Azure. The first `make up` builds the worker image, which downloads the
  Docling models (several GB, a few minutes). Later starts need no internet.

Set these once in your shell:

```bash
export PDF="backend/tests/fixtures/esd5581-rev10.pdf"
export BASE="http://localhost:8080/api"      # make up

# Run SQL in the stack's database. Usage: psqlx <<SQL ... SQL   (shell variables like $ID expand)
psqlx() { docker exec -i procurement-app-db-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -P pager=off'; }
```

`psqlx` is **not** a program you install. It is a small shell function, defined by the lines above,
that runs `psql` (the PostgreSQL command-line client) inside the `procurement-app-db-1` container:

- `psql` is the real Postgres CLI. It ships inside the database container, so you do not need
  Postgres installed on your Mac.
- `docker exec -i` passes what you type into the container. `psqlx` therefore reads SQL from
  standard input, so you write the query as a here-document (`<<SQL … SQL`) and do not have to escape
  the quotes inside it. Without it you would write
  `docker exec procurement-app-db-1 sh -c 'psql ... -c "SELECT …"'` and fight nested quotes.
- The container's own `$POSTGRES_USER` and `$POSTGRES_DB` are read inside the container, so the
  credentials stay out of this guide and out of your shell.

It exists only in the terminal where you ran the `export`/`psqlx()` lines. A new terminal needs
them again. Run `echo "SELECT 1;" | psqlx` to test it; it should print `1`.

## Part A: start the stack and check the migration

The worker is part of the default stack, so one command starts everything.

```bash
make up
docker compose ps
```

Expected: `db` (healthy), `api` (healthy), `worker` (running), `web` (running).

```bash
curl -s -o /dev/null -w "%{http_code}\n" "$BASE/health"   # expect 200
psqlx <<'SQL'
SELECT filename FROM schema_migrations ORDER BY filename;
\d elements
\d documents
SQL
```

Expected:

- `schema_migrations`: `0001_documents_jobs.sql` and `0002_parsing.sql`.
- `\d elements`: columns `id`, `document_id`, `ordinal`, `kind`, `label`, `text`, `source`,
  `section_path`, `pages`, `provenance`, `table_data`; a foreign key to `documents` with
  `ON DELETE CASCADE`; check constraints on `kind` and `source`; the index
  `elements_document_idx (document_id, ordinal)`.
- `\d documents`: the new nullable columns `manufacturer`, `part_family`, `document_number`,
  `revision`, `published`.

## Part B: upload and watch the document become `ready` (AC10)

Documents you uploaded in Phase 1 have **no elements** (they were never parsed), and uploading the
same bytes again only returns that old row (`duplicate: true`) without parsing it. Remove any old
copy first:

```bash
curl -s "$BASE/documents" | python3 -c 'import sys,json; [print(d["id"], d["status"], d["filename"]) for d in json.load(sys.stdin)]'
# for each old copy of the PDF you are about to test:
curl -s -o /dev/null -w "HTTP %{http_code}\n" -X DELETE "$BASE/documents/<old-id>"    # expect 204
```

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

Expected: the status goes `queued`, then `parsing` with `progress` showing `pages_done` and
`pages_total` (for example `{'pages_done': 3, 'pages_total': 9}`), then `ready` with `progress` back to
`None` and `error: None`. The `indexing` step is very short and you may not see it.

If it stays `queued`, the worker is not running (`docker compose ps`, `docker compose logs worker`).
The first parse after a fresh build is slower because the models load.

**If the loop prints only `ready`** (a small PDF can finish before the first poll), you did not miss
a bug: `progress` is only set while the status is `parsing`. To see it, poll faster and print every
line. Upload a new copy (not a duplicate: delete the old one first), then run:

```bash
while :; do
  s=$(curl -s "$BASE/documents/$ID" | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d["status"], d["progress"])')
  echo "$s"
  case "$s" in ready*|failed*) break;; esac
  sleep 0.5
done
```

Each line is `status progress`. Expect some `parsing {'pages_done': n, 'pages_total': 9}` lines before
`ready None`. If every line is `ready None`, the parse finished before the first poll; that is fine.

**Confirm it really parsed** (a `ready` document from an old upload has no elements):

```bash
curl -s "$BASE/documents/$ID/elements" | python3 -c 'import sys,json; print("elements:", len(json.load(sys.stdin)))'
curl -s "$BASE/documents/$ID" | python3 -c 'import sys,json; print(json.load(sys.stdin)["metadata"])'
```

Expected: `elements` is greater than 0 and `metadata` has `manufacturer`, `part_family` and `revision`
filled in. If both are empty, the document was never parsed: delete it and upload again.

## Part C: the document record and its metadata (AC7)

```bash
curl -s "$BASE/documents/$ID" | python3 -m json.tool
```

Expected: `status: ready`, `page_count: 9`, `progress: null`, `error: null`, and a `metadata` object.
For `esd5581-rev10.pdf`: `manufacturer` mentions onsemi, `part_family` is `ESD5581`, `revision` is
`Rev. 10`. For the other fixtures: ESD5581 Rev 6 gives `Rev. 6`, PDS3200 gives `Rev. 20-2`.
A field that could not be found is `null`, never made up.

Same thing from the table:

```bash
psqlx <<SQL
\x on
SELECT id, filename, status, page_count, manufacturer, part_family, document_number, revision,
       published, stage_progress, error
FROM documents WHERE id = '$ID';
SQL
```

Expected: the same values; `stage_progress` is `{}` once the document is `ready`.

The job that did the work:

```bash
psqlx <<SQL
SELECT kind, status, attempts, last_error, app_tid FROM jobs WHERE document_id = '$ID';
SQL
```

Expected: one row, `kind = ingest`, `status = done`, `attempts = 1`, `last_error` empty.

## Part D: the elements API (AC2, AC6, AC11)

### D1. Summary of everything parsed

```bash
curl -s "$BASE/documents/$ID/elements" | python3 -c '
import sys, json, collections
els = json.load(sys.stdin)
print("elements:", len(els))
print("by kind:  ", dict(collections.Counter(e["kind"] for e in els)))
print("by source:", dict(collections.Counter(e["source"] for e in els)))
bad = [e["id"] for e in els for p in e["provenance"]
       if not (0 <= p["bbox"][0] < p["bbox"][2] <= 1 and 0 <= p["bbox"][1] < p["bbox"][3] <= 1)]
print("elements with an invalid box:", len(bad))
pages = sorted({p["page"] for e in els for p in e["provenance"]})
print("pages with elements:", pages)
'
```

Expected:

- `by kind` has at least `heading`, `text`, `table` and `figure` for a datasheet.
- `by source` is `text_layer` for a born-digital PDF like ESD5581 (no `ocr` rows, AC3).
- `invalid box` is `0`, and every page number is between 1 and `page_count` (AC2).

### D2. One element in full

```bash
curl -s "$BASE/documents/$ID/elements?page=2&kind=table" | python3 -m json.tool | head -40
```

Expected: each element has `id`, `kind`, `label`, `text`, `source`, `section_path` and a `provenance`
list of `{page, bbox}` where `bbox` is four numbers between 0 and 1 (`x0, y0, x1, y1`, top-left
origin). `text` is the table rendered as markdown.

### D3. Filters

```bash
# page filter: every returned element touches page 2
curl -s "$BASE/documents/$ID/elements?page=2" | python3 -c '
import sys, json
els = json.load(sys.stdin)
print(len(els), "elements; all touch page 2:", all(any(p["page"] == 2 for p in e["provenance"]) for e in els))'

# kind filter: one kind, then several (comma separated)
curl -s "$BASE/documents/$ID/elements?kind=table"        | python3 -c 'import sys,json; print({e["kind"] for e in json.load(sys.stdin)})'
curl -s "$BASE/documents/$ID/elements?kind=table,figure" | python3 -c 'import sys,json; print({e["kind"] for e in json.load(sys.stdin)})'
```

Expected: `all touch page 2: True`, then `{'table'}`, then `{'table', 'figure'}` (or `{'table'}` alone
if the document has no figure).

### D4. Order

```bash
curl -s "$BASE/documents/$ID/elements?page=1" | python3 -c '
import sys, json
for e in json.load(sys.stdin)[:8]:
    print(e["kind"].ljust(10), e["section_path"], "|", e["text"][:60].replace("\n", " "))'
```

Expected: reading order (title and headings first, body text after), with `section_path` showing the
headings above each element.

### D5. Errors

```bash
curl -s -w "  HTTP %{http_code}\n" "$BASE/documents/$ID/elements?kind=banner"        # 422, lists the allowed kinds
curl -s -w "  HTTP %{http_code}\n" "$BASE/documents/$ID/elements?kind="              # 422
curl -s -w "  HTTP %{http_code}\n" "$BASE/documents/$ID/elements?page=0"             # 422
curl -s -w "  HTTP %{http_code}\n" "$BASE/documents/$ID/elements?page=abc"           # 422
curl -s -w "  HTTP %{http_code}\n" "$BASE/documents/not-a-uuid/elements"             # 422
curl -s -w "  HTTP %{http_code}\n" "$BASE/documents/00000000-0000-0000-0000-000000000000/elements"   # 404
```

Expected: the status shown in each comment. A page past the end (`?page=999`) is not an error: it returns
`[]`.

## Part E: the `elements` table (AC2, AC10, AC11)

These are the same elements as Part D, read straight from Postgres.

### E1. Counts

```bash
psqlx <<SQL
SELECT kind, source, count(*) FROM elements WHERE document_id = '$ID' GROUP BY kind, source ORDER BY kind, source;
SELECT count(*) AS total, min(ordinal) AS first, max(ordinal) AS last, count(DISTINCT ordinal) AS distinct_ordinals
FROM elements WHERE document_id = '$ID';
SQL
```

Expected: the first query matches the `by kind` and `by source` summary from D1. In the second, `first`
is `0`, `last` is `total - 1` and `distinct_ordinals` equals `total`: reading order has no gaps and no
repeats.

Cross-check the API against the table (the two numbers must be equal):

```bash
curl -s "$BASE/documents/$ID/elements" | python3 -c 'import sys,json; print("API:", len(json.load(sys.stdin)))'
echo "SELECT count(*) AS db FROM elements WHERE document_id = '$ID';" | psqlx
```

### E2. Pages and boxes

```bash
psqlx <<SQL
SELECT p AS page, count(*) AS elements
FROM elements, unnest(pages) AS p
WHERE document_id = '$ID' GROUP BY p ORDER BY p;

SELECT count(*) AS elements_outside_page_range
FROM elements e, documents d, unnest(e.pages) AS p
WHERE e.document_id = '$ID' AND d.id = e.document_id AND (p < 1 OR p > d.page_count);

SELECT count(*) AS invalid_boxes
FROM elements e, jsonb_array_elements(e.provenance) AS prov
WHERE e.document_id = '$ID'
  AND ((prov->'bbox'->>0)::float < 0 OR (prov->'bbox'->>2)::float > 1
    OR (prov->'bbox'->>1)::float < 0 OR (prov->'bbox'->>3)::float > 1
    OR (prov->'bbox'->>0)::float >= (prov->'bbox'->>2)::float
    OR (prov->'bbox'->>1)::float >= (prov->'bbox'->>3)::float);
SQL
```

Expected: a row per page (every page of a normal datasheet has elements), and `0` for both
`elements_outside_page_range` and `invalid_boxes` (AC2).

### E3. First rows in reading order

```bash
psqlx <<SQL
SELECT ordinal, kind, source, pages, section_path, left(replace(text, E'\n', ' '), 50) AS text
FROM elements WHERE document_id = '$ID' ORDER BY ordinal LIMIT 15;
SQL
```

### E4. Headings and section paths

```bash
psqlx <<SQL
SELECT section_path, count(*) FROM elements WHERE document_id = '$ID' GROUP BY section_path ORDER BY min(ordinal);
SQL
```

Expected: one row per section, each a list of heading texts (an empty `{}` for the title block).

### E5. The database rejects bad values

The `kind` and `source` columns have check constraints. This must fail, and the `ROLLBACK` leaves
nothing behind:

```bash
psqlx <<SQL
BEGIN;
INSERT INTO elements (id, document_id, ordinal, kind, text, source, pages, provenance)
VALUES (gen_random_uuid(), '$ID', 99999, 'banner', 'x', 'text_layer', '{1}', '[]');
ROLLBACK;
SQL
```

Expected: `ERROR: new row for relation "elements" violates check constraint`.

## Part F: tables (AC6, AC8)

The `table_data` column holds the table as `{"header_rows": [...], "rows": [...], "row_notes": [...]}`
with spanning cells already expanded into every cell they cover.

### F1. Table shapes

```bash
psqlx <<SQL
SELECT ordinal, pages,
       jsonb_array_length(table_data->'header_rows') AS header_rows,
       jsonb_array_length(table_data->'rows')        AS body_rows,
       jsonb_array_length(table_data->'row_notes')   AS notes,
       left(replace(text, E'\n', ' '), 40) AS text
FROM elements WHERE document_id = '$ID' AND kind = 'table' ORDER BY ordinal;

SELECT count(*) AS non_tables_with_table_data FROM elements WHERE document_id = '$ID' AND kind <> 'table' AND table_data IS NOT NULL;
SQL
```

Expected: one row per table, with at least one header row and one or more body rows.
`non_tables_with_table_data` is `0`. A table that continues over two pages is **one** row whose `pages`
lists both pages (for example `{3,4}`).

### F2. Symbols and units on ESD5581 Rev 10, page 2 (AC6)

Only for `esd5581-rev10.pdf`:

```bash
psqlx <<SQL
SELECT bool_or(table_data::text LIKE '%0.1 µA%')  AS has_0_1_uA,
       bool_or(table_data::text LIKE '%8/20 µs%') AS has_8_20_us,
       bool_or(table_data::text LIKE '%0.22 Ω%')  AS has_0_22_ohm,
       bool_or(table_data::text LIKE '%RθJA%')    AS has_RthetaJA,
       bool_or(table_data::text LIKE '%0.1 mA%')  AS wrong_mA,
       bool_or(table_data::text LIKE '%8/20 ms%') AS wrong_ms,
       bool_or(table_data::text LIKE '%RqJA%')    AS wrong_Rq
FROM elements WHERE document_id = '$ID' AND kind = 'table' AND 2 = ANY(pages);
SQL
```

Expected: the first four are `t`; the last three are `f`. The same check through the API:

```bash
curl -s "$BASE/documents/$ID/elements?page=2&kind=table" | python3 -c '
import sys, json
t = " ".join(e["text"] for e in json.load(sys.stdin))
for good in ("0.1 µA", "8/20 µs", "0.22 Ω", "RθJA"): print(good, good in t)
for bad in ("0.1 mA", "8/20 ms", "RqJA"): print("wrong:", bad, bad in t)'
```

### F3. PDS3200: a merged value and row notes (AC8)

Only for `pds3200.pdf` (upload it as in Part B, with its own `ID`):

```bash
psqlx <<SQL
SELECT r.row
FROM elements e, jsonb_array_elements(e.table_data->'rows') AS r(row)
WHERE e.document_id = '$ID' AND 2 = ANY(e.pages)
  AND (r.row::text LIKE '%VRRM%' OR r.row::text LIKE '%VRWM%' OR r.row::text ~ '"VR"');

SELECT r.row, e.table_data->'row_notes'->((r.i - 1)::int) AS notes
FROM elements e, jsonb_array_elements(e.table_data->'rows') WITH ORDINALITY AS r(row, i)
WHERE e.document_id = '$ID' AND 2 = ANY(e.pages) AND r.row::text LIKE '%RθJA%';
SQL
```

Expected: the VRRM, VRWM and VR rows each contain `200` (a value that spans three rows is repeated
into each); the RθJA rows carry the notes 6, 7 and 8.

## Part G: OCR modes (AC3, AC4, AC5), optional and slow

`PROCUREMENT_OCR_MODE` is `auto` (default), `force` or `off`. A born-digital PDF like ESD5581 has no
`ocr` rows in `auto` and `off`. To see the setting at work, change it, delete the document, upload
again and compare `source`:

```bash
# 1. in backend/.env set PROCUREMENT_OCR_MODE=off   (or force)
docker compose up -d --force-recreate worker
curl -s -o /dev/null -w "HTTP %{http_code}\n" -X DELETE "$BASE/documents/$ID"    # expect 204
export ID=$(curl -s -F "file=@$PDF;type=application/pdf" "$BASE/documents" | python3 -c 'import sys,json; print(json.load(sys.stdin)["id"])')
# 2. wait for ready (Part B loop), then:
echo "SELECT source, count(*) FROM elements WHERE document_id = '$ID' GROUP BY source;" | psqlx
```

Expected:

| Mode | `source` rows |
|---|---|
| `auto` | `text_layer` only for ESD5581; `ocr` rows appear only for pages with raster-only content (scans, label drawings) |
| `off` | `text_layer` only; a scanned page gives no text and the document is still `ready` |
| `force` | `ocr` rows appear; parsing is clearly slower |

Set the value back to `auto` and recreate the worker when you are done. Setting
`PROCUREMENT_OCR_ENGINE=vision_llm` (or `azure_document_intelligence`) must make the worker refuse to
start, with a message in `docker compose logs worker`.

## Part H: a parse that runs too long (AC9)

```bash
# in backend/.env: PROCUREMENT_PARSE_TIMEOUT_S=5
docker compose up -d --force-recreate worker
curl -s -o /dev/null -F "file=@backend/tests/fixtures/pds3200.pdf;type=application/pdf" "$BASE/documents"
sleep 30
curl -s "$BASE/documents" | python3 -c 'import sys,json; [print(d["status"], d["error"]) for d in json.load(sys.stdin) if d["filename"].startswith("pds3200")]'
echo "SELECT d.status, d.error, j.status AS job, j.attempts FROM documents d JOIN jobs j ON j.document_id = d.id WHERE d.filename LIKE 'pds3200%';" | psqlx
docker compose exec worker ps aux | grep -c parse_child       # no parse process left behind (the count is 1: the grep itself)
```

Expected: `failed` with the message `parsing took longer than 1 minute and was stopped` (the limit is shown in
whole minutes), the job `failed` with `attempts = 1` (a timeout is not retried), no leftover parse
process. The message is the same fixed text for every timeout, with no file content. Remove the line
from `backend/.env`, recreate the worker, and delete the failed document.

## Part I: delete removes everything (AC11 cascade)

```bash
curl -s -o /dev/null -w "HTTP %{http_code}\n" -X DELETE "$BASE/documents/$ID"                 # expect 204
curl -s -o /dev/null -w "HTTP %{http_code}\n" "$BASE/documents/$ID/elements"                   # expect 404
psqlx <<SQL
SELECT (SELECT count(*) FROM elements WHERE document_id = '$ID') AS elements,
       (SELECT count(*) FROM jobs     WHERE document_id = '$ID') AS jobs,
       (SELECT count(*) FROM documents WHERE id          = '$ID') AS documents;
SQL
docker exec procurement-app-api-1 find /data/blobs -type f -ls
```

Expected: `0`, `0`, `0`, and the blob file for that document is gone. Deleting while the status is
`parsing` also works: the parse stops, no row is re-created and the document is not listed.

## Part J: the worker is isolated (AC12)

```bash
docker compose exec api sh -c 'python -c "import docling"'      # expect ModuleNotFoundError: the API image has no Docling
docker compose exec worker sh -c 'python -c "import docling; print(docling.__file__)"'   # works
```

The Docling child process receives only the variables in `CHILD_ENV_ALLOWLIST`
(`library/adapters/outbound/docling/isolated.py`): no API key and no database URL. To prove that the
worker parses without network, stop the stack, turn off your Wi-Fi, run `make up`, and upload a new PDF:
it must still reach `ready`.

## Part K: logs and KPIs (AC13)

```bash
docker compose logs worker | grep -E "procurement.ingestion" | tail -10
docker compose logs worker | grep -E "ingestion|parse" | tail -10
```

Expected: KPI lines for `ingestion.stage.runs` (`stage=parse`, `outcome=success`), `ingestion.pages`,
`ingestion.elements` (labels `kind` and `source` only) and `jobs`. After a timeout (Part H):
`outcome=failure` with `error_type=ParseTimeoutError`. Log lines from the parse child carry the same
`app_tid` as the job (`SELECT app_tid FROM jobs ...`). No document ids, file names or text appear in
the metric labels.

## Part L: automated gates (AC14, AC1 to AC8 on real files)

Run these with the stack stopped to avoid confusion.

```bash
make ai-test                 # lint, types, unit tests, 80% coverage gate; no Docling needed
make ai-check                # generated agent files are up to date
make down
make dev-db
make test-integration        # Postgres adapters, migration 0002, the API over HTTP (Phase 1 and 2)
make test-parser             # real Docling on the fixtures; slow; needs `uv sync --extra worker`
docker stop procurement-dev-db
```

Expected: all green. Last recorded unit run: 489 tests passing at 93% coverage.
`make test-parser` covers AC1 to AC8 on real files; a test whose fixture is missing is skipped, and says
so (`sit7101.pdf` is not in the repo). If a table-text assertion fails, tell the tester which one: those
assertions depend on how Docling reads each fixture.

Do not run `make dev-db` while `make up` is running: both use the same data volume.

## Part M: the dev path (without Docker for the API and worker)

```bash
make dev-db                                                   # terminal 1
make dev-api                                                  # terminal 2: API on http://localhost:8000
scripts/with-dev-env.sh uv run --extra worker python -m procurement_app.bootstrap.worker   # terminal 3
```

Use `http://localhost:8000/api` as `BASE` and the container `procurement-dev-db` in `psqlx`. Without
a prepared models folder the worker downloads the Docling models on the first parse.

## Checklist

| AC | What it means | Covered by |
|---|---|---|
| AC1 | `sit7101.pdf`: 16 pages, 10 or more tables, "Table 2" merged over pages 3 and 4, no footer text | `make test-parser`; Part F1 (merged table) |
| AC2 | Every element has a page in range and a valid normalized box | D1, E2 |
| AC3 | `auto` OCRs only raster regions; `force` all; `off` none; `ocr` source tagged | G, `make ai-test` (options mapping) |
| AC4 | Raster label drawing on a digital page gets `source=ocr` | `make test-parser` |
| AC5 | A fully scanned page gets text in `auto` | `make test-parser` |
| AC6 | Symbols and units read correctly (`µA`, `µs`, `Ω`, `RθJA`) | F2 |
| AC7 | Revision stored on `documents` and returned by the API | C |
| AC8 | PDS3200 merged value and row notes | F3 |
| AC9 | Timeout kills the parse, fixed message, job final, KPI recorded | H, K |
| AC10 | Progress while parsing; `queued, parsing, indexing, ready` | B, C |
| AC11 | Elements endpoint with `page` and `kind` filters, 404 and 422 | D3, D5, E1, I |
| AC12 | Docling only in the worker child, no secrets, no Docling in the API image, offline | J |
| AC13 | KPIs, `app_tid` in child logs, all SQL through `sql()` | K, `make ai-test` |
| AC14 | `make ai-test` green without the `worker` extra | L |

## Troubleshooting

- **Elements are empty for a `ready` document:** it was uploaded before Phase 2, so it was never parsed.
  Delete it and upload again (Part B). A duplicate upload does not re-parse.
- **Status stays `queued`:** the worker is not running or is still loading models. Check
  `docker compose ps` and `docker compose logs worker`.
- **`failed` with "the PDF could not be parsed":** open the worker log; the exception type and text are
  in the log and in `jobs.last_error`, but never in `documents.error` (that holds a fixed message).
- **`failed` with "parsing took longer than ..." on a normal PDF:** `PROCUREMENT_PARSE_TIMEOUT_S` is
  too low for the machine (the default is 1200 seconds). The worker has a 12 GB memory limit; OCR on
  CPU is slow.
- **Rows look empty in your database tool:** you are connected to the dev container
  (`localhost:5432`), but the stack writes to `procurement-app-db-1`. Use `psqlx` from this guide.
- **`403` or `400 Invalid host header`:** see the troubleshooting list in [phase-1.md](phase-1.md).
