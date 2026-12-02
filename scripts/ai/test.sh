#!/usr/bin/env bash
# Test gate used by the tester agent and CI. Exit non-zero on any failure.
# Stack is auto-detected (Python first, then Go). Override with:
#   AI_TEST_CMD="npm test" make ai-test
set -euo pipefail
cd "$(git rev-parse --show-toplevel 2>/dev/null || pwd)"

if [[ -n "${AI_TEST_CMD:-}" ]]; then
  echo "==> $AI_TEST_CMD"; eval "$AI_TEST_CMD"; exit $?
fi


# Frontend (React/TS) checks, if the app has a frontend/ folder with dependencies installed.
frontend_checks() {
  [[ -f frontend/package.json ]] || return 0
  if [[ ! -d frontend/node_modules ]]; then
    echo "--  frontend/node_modules missing (npm --prefix frontend ci): frontend checks skipped"; return 0
  fi
  echo "==> frontend typecheck"; npm --prefix frontend run --silent typecheck
  echo "==> frontend tests";     npm --prefix frontend run --silent test
}

# Python project root: backend/ in this repo (falls back to the repo root).
PY_DIR=.
[[ -f backend/pyproject.toml ]] && PY_DIR=backend

if [[ -f $PY_DIR/pyproject.toml || -f $PY_DIR/requirements.txt || -f $PY_DIR/setup.py ]]; then
  pushd "$PY_DIR" >/dev/null
  # Use uv if the project uses it, otherwise the active virtualenv's python.
  if [[ -f uv.lock ]] && command -v uv >/dev/null; then PY=(uv run python); else PY=(python3); fi
  have() { "${PY[@]}" -c "import importlib.util,sys; sys.exit(importlib.util.find_spec('$1') is None)"; }

  if have ruff; then
    echo "==> ruff check";        "${PY[@]}" -m ruff check .
    echo "==> ruff format --check"; "${PY[@]}" -m ruff format --check .
  else echo "--  ruff not installed (pip install ruff): lint skipped"; fi

  if have mypy; then
    echo "==> mypy";              "${PY[@]}" -m mypy .
  else echo "--  mypy not installed (pip install mypy): type check skipped"; fi

  if ! have pytest; then echo "pytest is required: pip install pytest pytest-cov" >&2; exit 2; fi
  cov=(); have pytest_cov && cov=(--cov --cov-report=term-missing:skip-covered --cov-fail-under="${AI_COV_MIN:-80}")
  echo "==> pytest ${cov[*]:-}"
  "${PY[@]}" -m pytest -q ${cov[@]+"${cov[@]}"}
  popd >/dev/null
  frontend_checks
  exit 0
fi

if [[ -f go.mod ]]; then
  echo "==> go build ./...";  go build ./...
  echo "==> go vet ./...";    go vet ./...
  echo "==> go test -race";   go test -race -count=1 -coverprofile=coverage.out ./...
  go tool cover -func=coverage.out | tail -n 1
  exit 0
fi

echo "No pyproject.toml, requirements.txt or go.mod found. Set AI_TEST_CMD for your stack." >&2
exit 2
