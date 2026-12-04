-- 0001: document registry and job queue (build-plan phase 1).
-- Forward-only. Never edit this file after it is merged; add 0002_*.sql instead.

CREATE TABLE IF NOT EXISTS documents (
    id             uuid PRIMARY KEY,
    filename       text        NOT NULL,
    sha256         char(64)    NOT NULL UNIQUE,
    page_count     integer     CHECK (page_count IS NULL OR page_count >= 1),
    status         text        NOT NULL
        CHECK (status IN ('queued', 'parsing', 'indexing', 'ready', 'failed')),
    stage_progress jsonb       NOT NULL DEFAULT '{}'::jsonb,
    error          text,
    created_at     timestamptz NOT NULL,
    updated_at     timestamptz NOT NULL DEFAULT now(),
    -- The upload's application transaction id (docs/architecture.md section 11.1).
    created_app_tid char(32)
);

CREATE TABLE IF NOT EXISTS jobs (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id uuid        NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    kind        text        NOT NULL DEFAULT 'ingest',
    status      text        NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'done', 'failed')),
    attempts    integer     NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    locked_at   timestamptz,
    last_error  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    -- The upload's transaction id; the worker binds it again while processing the job.
    app_tid     char(32)
);

-- The claim query scans only queued jobs, oldest first.
CREATE INDEX IF NOT EXISTS jobs_queued_idx ON jobs (created_at) WHERE status = 'queued';
-- Cascade deletes and "jobs of a document" lookups.
CREATE INDEX IF NOT EXISTS jobs_document_idx ON jobs (document_id);
