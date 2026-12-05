# Migrations

Numbered plain-SQL files, applied in order at startup by the API and by the worker
(`bootstrap/migrations.py`, serialized with a Postgres advisory lock). Applied so far:
`0001_documents_jobs.sql`, `0002_parsing.sql`. Rules:

- One change per file: `NNNN_short_name.sql`, never edit a file after it is merged.
- Write forward-only, idempotent-where-possible SQL (`IF NOT EXISTS`).
- The runner records applied files in a `schema_migrations` table.
- Every table that stores work for a user action has an `app_tid char(32)` column
  (see docs/architecture.md section 11.1).
