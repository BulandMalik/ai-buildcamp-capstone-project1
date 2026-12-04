#!/usr/bin/env bash
# Run a command in backend/ with the same environment the containers get, for local
# development outside Docker: backend/.env (read by the app itself) plus the shared
# values from the root .env that docker compose would inject.
#   scripts/with-dev-env.sh uv run uvicorn ...     (used by make dev-api, test-integration)
set -euo pipefail
cd "$(dirname "$0")/.."
[[ -f .env ]] || { echo "Missing .env: run make setup" >&2; exit 1; }
set -a; source ./.env; set +a
export PROCUREMENT_DATABASE_URL="postgresql://${POSTGRES_USER}:${POSTGRES_PASSWORD}@localhost:5432/${POSTGRES_DB}"
export PROCUREMENT_LANGFUSE_PUBLIC_KEY="${LANGFUSE_PROJECT_PUBLIC_KEY:-}"
export PROCUREMENT_LANGFUSE_SECRET_KEY="${LANGFUSE_PROJECT_SECRET_KEY:-}"
export PROCUREMENT_LANGFUSE_BASE_URL="http://localhost:${LANGFUSE_PORT:-3000}"
cd backend
exec "$@"
