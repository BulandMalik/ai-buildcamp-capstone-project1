# Verify Phase 1: document upload, registry, job queue, worker

How to check, by hand, that Phase 1 works. Each step says what to run and what you
should see. The acceptance criteria (AC1 to AC11) come from
[`.ai/runs/20261202-phase1-document-upload/01-plan.md`](../../.ai/runs/20261202-phase1-document-upload/01-plan.md).

Run every command from the `procurement-app/` folder.

## What you need

- Docker Desktop running.
- A PDF you can upload. This guide uses `ESD5581-D.pdf` (about 300 KB, 9 pages).
  Replace the path with your own file if you use a different one.
- `root .env` and `backend/.env` filled in (`make setup` creates them). Phase 1 does not
  call Azure, so the model settings only need to be valid, not working.

Set these once in your shell:

```bash
export PDF="/Users/bulandmalik/Downloads/ESD5581-D.pdf"
export BASE="http://localhost:8080/api"      # make up
```

## Part A: start the stack

Phase 1 runs the worker in the default stack, so one command starts everything.

```bash
make up
docker compose ps
```

Expected: `db` (healthy), `api` (healthy), `worker` (running), `web` (running). The
worker is listed without any `--profile` flag.

Check the app answers:

```bash
curl -s -o /dev/null -w "%{http_code}\n" "$BASE/health"   # expect 200
```

Check that the migration ran (AC11, and the migration runner):

```bash
docker exec procurement-app-db-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT filename FROM schema_migrations;"'
```

Expected: one row, `0001_documents_jobs.sql`.

## Part B: happy path (AC1, AC5)

### B1. Upload a valid PDF

```bash
curl -s -w "\nHTTP %{http_code}\n" -F "file=@$PDF;type=application/pdf" "$BASE/documents"
```

Expected: `HTTP 202`, with a JSON body that has `id`, `filename`, `status`, `duplicate`.
`duplicate` is `false`.

Save the id from that response for the rest of this guide. If you're using a new shell,
you can also take the id from the first upload like this (this only works the first time,
because repeating the upload returns `duplicate: true`):

```bash
export ID=$(curl -s -F "file=@$PDF;type=application/pdf" "$BASE/documents" | python3 -c 'import sys,json; print(json.load(sys.stdin)["id"])')
```

### B2. The worker moves it to `ready`

```bash
curl -s "$BASE/documents/$ID"
```

Expected, within a few seconds: `"status": "ready"`, `"page_count": 9`, `"error": null`.

If it stays `queued`, the worker is not running. See the troubleshooting section.

### B3. The list and the file endpoints (AC5)

```bash
curl -s "$BASE/documents"                          # JSON array, includes this document
curl -s -o downloaded.pdf -w "HTTP %{http_code}\n" "$BASE/documents/$ID/file"
cmp "$PDF" downloaded.pdf && echo "identical bytes"
```

Expected: the list contains the document with its status. The file endpoint returns
`HTTP 200`, and the downloaded file is byte-identical to the original (`cmp` prints
`identical bytes`). Delete `downloaded.pdf` afterwards.

Also check the headers (AC5 and the security fix for file serving):

```bash
curl -s -D - -o /dev/null "$BASE/documents/$ID/file" | grep -iE "content-type|content-disposition|x-content-type"
```

Expected: `application/pdf`, `inline`, and `nosniff`.

### B4. Duplicate upload returns the same id (AC3)

```bash
curl -s -w "\nHTTP %{http_code}\n" -F "file=@$PDF;type=application/pdf" "$BASE/documents"
```

Expected: `HTTP 200` (not 202), the same `id` as B1, and `"duplicate": true`. Check the
database shows still one row (Part D).

## Part C: rejected uploads (AC2)

Each case must return an error and create nothing. Check the database after each one
(Part D shows the query). Run from any folder, using `/tmp`:

```bash
# Not a PDF (wrong magic bytes): expect 400
printf 'hello, this is not a pdf' > /tmp/not-a-pdf.pdf
curl -s -w "\nHTTP %{http_code}\n" -F "file=@/tmp/not-a-pdf.pdf" "$BASE/documents"

# Empty file: expect 400
: > /tmp/empty.pdf
curl -s -w "\nHTTP %{http_code}\n" -F "file=@/tmp/empty.pdf" "$BASE/documents"

# Starts like a PDF but is corrupt: expect 400
printf '%%PDF-1.4\nthis is not a real pdf body' > /tmp/corrupt.pdf
curl -s -w "\nHTTP %{http_code}\n" -F "file=@/tmp/corrupt.pdf" "$BASE/documents"

# Over the size limit (100 MB + a little): expect 413
(printf '%%PDF-1.4\n'; head -c 104857600 /dev/zero) > /tmp/too-big.pdf
curl -s -w "\nHTTP %{http_code}\n" -F "file=@/tmp/too-big.pdf" "$BASE/documents"
```

Expected: `400` with a readable message for the first three, `413` for the last. Each
response body has a `detail` message.

Encrypted PDF (optional, needs a file you already have): upload a password-protected
PDF. Expected: `400` with a message saying the file is encrypted. If you don't have one,
skip this case and say so in your notes.

Clean up:

```bash
rm -f /tmp/not-a-pdf.pdf /tmp/empty.pdf /tmp/corrupt.pdf /tmp/too-big.pdf
```

## Part D: the database and the blob (AC1, AC3, AC7)

Run these against the stack's database (`procurement-app-db-1`):

```bash
docker exec procurement-app-db-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT id, filename, status, page_count, left(sha256,12) AS sha, created_app_tid FROM documents;"'
docker exec procurement-app-db-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT document_id, kind, status, attempts, app_tid FROM jobs;"'
```

Expected after B1 to B4:

- `documents`: **one** row for `ESD5581-D.pdf`, `status = ready`, `page_count = 9`,
  `sha` starts with `3139c2ffd2ea`, `error` empty, and `created_app_tid` filled in.
- `jobs`: **one** row for that document, `kind = ingest`, `status = done`, `attempts = 1`,
  and the same `app_tid` as the document.
- Rejected uploads from Part C add **no** rows.

Check the blob (AC3, AC10):

```bash
docker exec procurement-app-api-1 find /data/blobs -type f -ls
```

Expected: exactly one file, `/data/blobs/documents/<id>.pdf`, 308,806 bytes for
`ESD5581-D.pdf`. The name is always the document id, never the original filename.

Check the migration and the table shape once more:

```bash
docker exec procurement-app-db-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\d documents"'
```

## Part E: app_tid carried end to end (AC7)

Send your own transaction id and follow it through the logs and the database. Use a PDF
you have **not** uploaded before: a duplicate is not enqueued, so the worker never sees it.

```bash
export TID=$(openssl rand -hex 16)
export NEW_PDF="/path/to/a-different.pdf"     # any valid PDF you have not uploaded yet
curl -s -w "\nHTTP %{http_code}\n" -H "X-App-Tid: $TID" -F "file=@$NEW_PDF;type=application/pdf" "$BASE/documents"
```

Expected: `HTTP 202`. Then, after a few seconds:

```bash
docker compose logs worker | grep "$TID" | head -5
docker exec procurement-app-db-1 sh -c "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -c \"SELECT created_app_tid FROM documents WHERE created_app_tid = '$TID';\""
```

Expected: worker log lines carry `"app_tid": "$TID"`, and the document row has the same
`created_app_tid`. The job row's `app_tid` matches too.

## Part F: worker behaviour (AC1, AC6 in production)

Show that uploads wait for the worker, then finish once it runs:

```bash
docker compose stop worker
curl -s -o /dev/null -w "HTTP %{http_code}\n" -F "file=@/path/to/another.pdf" "$BASE/documents"   # a new PDF
# check: status is "queued"
docker compose start worker
# after a few seconds: status is "ready"
```

Use a different PDF so this is a new document, not a duplicate. Expected: `queued` while
the worker is stopped, `ready` after it starts.

Check the worker logs show the ingest:

```bash
docker compose logs worker | grep -E "ingesting|is ready" | tail -5
```

## Part G: delete and not-found (AC4)

```bash
curl -s -o /dev/null -w "HTTP %{http_code}\n" -X DELETE "$BASE/documents/$ID"         # expect 204
curl -s -o /dev/null -w "HTTP %{http_code}\n" "$BASE/documents/$ID"                    # expect 404
curl -s -o /dev/null -w "HTTP %{http_code}\n" "$BASE/documents/$ID/file"               # expect 404
curl -s -o /dev/null -w "HTTP %{http_code}\n" -X DELETE "$BASE/documents/$ID"         # expect 404
curl -s -o /dev/null -w "HTTP %{http_code}\n" "$BASE/documents/00000000-0000-0000-0000-000000000000"   # expect 404
```

Then check the cascade (Part D queries): the document row is gone and its `jobs` row
is gone too. The blob file is removed as well:

```bash
docker exec procurement-app-api-1 find /data/blobs -type f -ls
```

## Part H: filename safety (AC10)

Upload a PDF with a hostile filename:

```bash
curl -s -w "\nHTTP %{http_code}\n" -F "file=@$PDF;type=application/pdf;filename=../../etc/x.pdf" "$BASE/documents"
```

Expected: `HTTP 202`. The stored `filename` has no `../` and no folder parts. The blob is
still under `/data/blobs/documents/<id>.pdf`. Then delete it (Part G).

## Part I: cross-site upload guard (security fix S3)

A request that a browser marks as cross-site must be refused:

```bash
curl -s -o /dev/null -w "HTTP %{http_code}\n" -H "Sec-Fetch-Site: cross-site" -F "file=@$PDF" "$BASE/documents"   # expect 403
```

Expected: `403`, and no new row. A plain `curl` with no browser headers still works.

## Part J: logs and KPIs (AC9)

```bash
docker compose logs api | grep "procurement.documents.uploads" | tail -3
docker compose logs worker | grep "procurement.jobs" | tail -3
```

Expected: upload lines with `outcome` of `accepted`, `duplicate` or `rejected` (rejections
also carry `error_type`). Job lines with `outcome` of `success`, and `retried` or
`failure` for failed jobs. No document ids or filenames appear in the labels.

## Part K: automated gates

These check the code. Run them with the stack stopped to avoid confusion.

```bash
make ai-test          # lint, types, unit tests, 80% coverage gate
make ai-check         # generated agent files are up to date
```

Expected: both finish with no errors. Last recorded run: 312 backend tests passing at
96.18% coverage. Frontend tests run as part of `make ai-test`.

Integration tests need Postgres on `localhost:5432`, which the stack's database does not
publish. Stop the stack first, then start the dev database:

```bash
make down
make dev-db
make test-integration
```

Expected: all 27 integration tests pass. They cover the migration runner, the Postgres
repository and job queue, the two-worker `SKIP LOCKED` test (AC6), the duplicate-upload
race, and the cascade delete. These were **not** run before this guide was written; they
are the first thing to check.

When finished:

```bash
docker stop procurement-dev-db      # the dev database is started with --rm, so it is removed too
```

Security scans (`make ai-security`) can fail in the sandbox because the agent cannot write
`.ai/security-raw/`. Run them from your own terminal instead.

## Part L: the dev path (without Docker for the API)

Use this if you want to run the API and worker from your terminal instead of `make up`.
Both need the database, so start it first.

```bash
make dev-db                                  # terminal 1
make dev-api                                 # terminal 2: API on http://localhost:8000
scripts/with-dev-env.sh uv run python -m procurement_app.bootstrap.worker   # terminal 3
```

Then use `http://localhost:8000/api` as `BASE`, and open `http://localhost:8000/docs` for
the Swagger page. Blobs go to `backend/data/blobs/documents/<id>.pdf`. Check the database
with `docker exec procurement-dev-db psql ...` (same queries, different container name).

Do not run `make dev-db` while `make up` is running: both use the same data volume.

## Checklist

| AC | What it means | Covered by |
|---|---|---|
| AC1 | Valid PDF returns 202, row `queued`, then `ready` with `page_count` | B1, B2, Part F |
| AC2 | Non-PDF, corrupt, encrypted, too many pages return 400; over-size returns 413; nothing stored | Part C, Part D |
| AC3 | Same bytes give the same id; one row, one job, one blob | B4, Part D |
| AC4 | Delete returns 204, cascades; unknown id returns 404 | Part G |
| AC5 | List shows documents; file endpoint returns original bytes as PDF | B3 |
| AC6 | Two workers never claim the same job | Integration suite (Part K) |
| AC7 | `app_tid` stored on the job and document, logged by the worker | Part E, Part D |
| AC8 | Every SQL statement starts with the `app_tid` comment | Automated test (Part K) |
| AC9 | KPI labels correct, no ids in labels | Part J |
| AC10 | Hostile filenames stored as display names only; blob path is `documents/<id>.pdf` | Part H, Part D |
| AC11 | Worker runs in the default `make up`; no `--profile` flag | Part A, Part F |

## Troubleshooting

- **`make dev-api` waits and then fails:** the database is not running. Run `make dev-db`
  first. The API applies migrations and opens the connection pool at startup.
- **Status stays `queued`:** the worker is not running. In the stack, `docker compose ps`
  should show `worker` running. In dev, start the worker command from Part L.
- **Rows look empty in your database tool:** you are connected to the dev container
  (`localhost:5432`), but the stack writes to `procurement-app-db-1`. Use the commands in
  this guide, which target the right container.
- **`403` on upload from curl:** a browser-style `Sec-Fetch-Site` header from another site
  was sent. Plain `curl` should not get this. Remove the header.
- **`400 Invalid host header`:** the request used a hostname the API does not allow. Use
  `localhost` or `127.0.0.1`. For another hostname, add it to `PROCUREMENT_ALLOWED_HOSTS`
  in `backend/.env` and restart the API.
- **Upload is slow to return:** the upload reads the whole file into memory. Large files
  (close to 100 MB) take a few seconds.
