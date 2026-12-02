#!/usr/bin/env bash
# Security gate used by the security agent and CI.
# Runs every scanner that is installed; missing scanners are reported, not fatal,
# unless AI_SECURITY_STRICT=1 (recommended in CI). Fails on any scanner finding.
set -uo pipefail
cd "$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
OUT=".ai/security-raw"; mkdir -p "$OUT"
fail=0; missing=()

run() { # name, command...
  local name=$1; shift
  if ! command -v "$1" >/dev/null 2>&1; then missing+=("$name"); echo "--  $name: not installed"; return; fi
  echo "==> $name"
  if "$@" >"$OUT/$name.txt" 2>&1; then echo "    ok"; else echo "    FINDINGS (see $OUT/$name.txt)"; fail=1; fi
}

run gitleaks gitleaks detect --no-banner --redact --source .

# Python project root: backend/ in this repo (falls back to the repo root).
PY_DIR=.
[[ -f backend/pyproject.toml ]] && PY_DIR=backend
if [[ -f $PY_DIR/pyproject.toml || -f $PY_DIR/requirements.txt || -f $PY_DIR/setup.py ]]; then
  # bandit: Python SAST. Tests are excluded (asserts are fine there).
  run bandit bandit -r "$PY_DIR" -q -ll -x "$PY_DIR/tests,$PY_DIR/.venv,./venv,./node_modules,./frontend"
  # pip-audit: known CVEs in dependencies. Audits requirements.txt if present,
  # otherwise the current environment (activate the project's venv first).
  # With uv, audit exactly what ships (app deps + all extras, no dev tools), from the lock.
  if [[ -f $PY_DIR/uv.lock ]] && command -v uv >/dev/null; then
    uv export --project "$PY_DIR" --frozen --no-dev --all-extras --no-emit-project \
      --format requirements-txt -o "$OUT/requirements.audit.txt" >/dev/null 2>&1
    run pip-audit pip-audit -r "$OUT/requirements.audit.txt" --disable-pip
  elif [[ -f $PY_DIR/requirements.txt ]]; then run pip-audit pip-audit -r "$PY_DIR/requirements.txt"
  else run pip-audit pip-audit; fi
fi

if [[ -f go.mod ]]; then
  run govulncheck govulncheck ./...
  run gosec       gosec -quiet -exclude-generated ./...
fi

run semgrep semgrep scan --config p/default --error --quiet --metrics=off
if [[ -f frontend/package-lock.json ]]; then
  run npm-audit npm --prefix frontend audit --audit-level=high --omit=dev
fi

if ((${#missing[@]})); then
  echo "Missing scanners: ${missing[*]}"
  echo "Install (Python): pip install bandit pip-audit semgrep"
  echo "Install (gitleaks): brew install gitleaks  (or see github.com/gitleaks/gitleaks/releases)"
  echo "Install (Go): go install golang.org/x/vuln/cmd/govulncheck@latest github.com/securego/gosec/v2/cmd/gosec@latest"
  [[ "${AI_SECURITY_STRICT:-0}" == "1" ]] && fail=1
fi
exit $fail
