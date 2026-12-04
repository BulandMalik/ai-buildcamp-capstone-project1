-- Runs once, when the Postgres volume is first created (docker-entrypoint-initdb.d).
-- Schema changes do NOT go here: they are numbered files in db/migrations/,
-- applied by the API at startup, so they also run on existing databases.
CREATE EXTENSION IF NOT EXISTS vector;
