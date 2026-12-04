#!/usr/bin/env bash
# Undo `make setup`. By default removes only what is cheap to recreate:
# stops the stack and deletes dependency folders, caches and build output.
#
#   make unsetup                      stop containers, remove .venv, node_modules, caches
#   make unsetup ARGS=--volumes       also delete Docker volumes: DATABASE, uploaded files, Langfuse data
#   make unsetup ARGS=--images        also delete the images this project built
#   make unsetup ARGS=--env           also delete all env files (.env, backend/, frontend/, db/)
#   make unsetup ARGS=--tools         also remove tools that setup installed (from .setup-state)
#   make unsetup ARGS=--all           all of the above
#   add --dry-run to see what would happen, --yes to skip questions
#
# Never touches: your code, the git repository, Docker, Node.js, or tools setup did not install.
set -euo pipefail
cd "$(dirname "$0")/.."

YES=0 DRY=0 VOLUMES=0 IMAGES=0 ENVFILE=0 TOOLS=0
for arg in "$@"; do
  case "$arg" in
    --yes|-y) YES=1 ;;
    --dry-run) DRY=1 ;;
    --volumes) VOLUMES=1 ;;
    --images) IMAGES=1 ;;
    --env) ENVFILE=1 ;;
    --tools) TOOLS=1 ;;
    --all) VOLUMES=1 IMAGES=1 ENVFILE=1 TOOLS=1 ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

STATE=.setup-state
export PATH="$HOME/.local/bin:$PATH"
if [[ -t 1 ]]; then B=$'\e[1m' G=$'\e[32m' Y=$'\e[33m' N=$'\e[0m'; else B= G= Y= N=; fi
step() { printf '\n%s==> %s%s\n' "$B" "$1" "$N"; }
ok()   { [[ $DRY == 1 ]] || printf '  %s✓%s %s\n' "$G" "$N" "$1"; }
skip() { printf '  %s-%s %s\n' "$Y" "$N" "$1"; }
has()  { command -v "$1" >/dev/null 2>&1; }
run()  { if [[ $DRY == 1 ]]; then echo "  would run: $*" >&2; else "$@"; fi; }
ask()  {
  [[ $YES == 1 || $DRY == 1 ]] && return 0
  [[ -t 0 ]] || { skip "not interactive; rerun with --yes to allow: $1"; return 1; }
  read -r -p "  $1 [y/N] " reply; [[ $reply == [yY]* ]]
}
in_state() { grep -q "^$1=" "$STATE" 2>/dev/null; }
state_val() { grep "^$1=" "$STATE" 2>/dev/null | head -1 | cut -d= -f2-; }

[[ $DRY == 1 ]] && echo "${B}Dry run: nothing is changed.${N}"

# ---------------------------------------------------------------- 1. containers
step "Stopping the Docker stack"
if has docker && docker info >/dev/null 2>&1; then
  # Every compose file in the repo, so add-ons (Langfuse, Ollama, Milvus...) stop too.
  files=(-f docker-compose.yml)
  for f in compose.*.yml; do [[ -f $f ]] && files+=(-f "$f"); done
  down=(docker compose "${files[@]}" --profile '*' down --remove-orphans)
  if [[ $VOLUMES == 1 ]]; then
    echo "  This deletes the database, all uploaded datasheets and all Langfuse traces."
    if ask "Delete Docker volumes for procurement-app?"; then down+=(--volumes); else VOLUMES=0; fi
  fi
  [[ $IMAGES == 1 ]] && down+=(--rmi local)
  if run "${down[@]}" >/dev/null 2>&1; then
    ok "stack stopped$([[ $VOLUMES == 1 ]] && echo ', volumes deleted')$([[ $IMAGES == 1 ]] && echo ', images deleted')"
  else
    skip "nothing to stop (or compose reported an error; run: docker compose ls)"
  fi
  [[ $VOLUMES == 0 ]] && skip "volumes kept (database, uploads, Langfuse): add --volumes to delete"
else
  skip "Docker not running: containers and volumes left as they are"
fi

# ---------------------------------------------------------------- 2. local files
step "Removing dependencies, caches and build output"
paths=(
  backend/.venv backend/.mypy_cache backend/.pytest_cache backend/.ruff_cache
  backend/.coverage backend/coverage.xml backend/htmlcov
  frontend/node_modules frontend/dist
  .ai/security-raw /tmp/procurement-setup-test.log /tmp/procurement-setup-security.log
)
for p in "${paths[@]}"; do
  if [[ -e $p ]]; then run rm -rf -- "$p"; ok "removed $p"; fi
done
found=$(find backend -type d -name __pycache__ -not -path '*/.venv/*' 2>/dev/null | head -1 || true)
if [[ -n $found ]]; then
  run find backend -type d -name __pycache__ -not -path '*/.venv/*' -prune -exec rm -rf {} +
  ok "removed __pycache__ folders"
fi
if [[ -d data ]]; then
  skip "data/ kept (local blobs from dev runs); delete it yourself if you want"
fi

# ---------------------------------------------------------------- 3. .env
step "Env files (.env, backend/.env, frontend/.env, db/.env)"
envs=(); for f in .env backend/.env frontend/.env db/.env; do [[ -f $f ]] && envs+=("$f"); done
if ((${#envs[@]} == 0)); then
  skip "no env files"
elif [[ $ENVFILE == 1 ]] && ask "Delete ${envs[*]}? They hold your Azure key and local passwords (no backup is made)"; then
  run rm -f -- "${envs[@]}"; ok "removed ${envs[*]}"
else
  skip "kept ${envs[*]}: add --env to delete them"
fi

# ---------------------------------------------------------------- 4. tools
step "Tools installed by setup"
if [[ ! -f $STATE ]]; then
  skip "no record of installed tools (.setup-state missing); nothing removed"
elif [[ $TOOLS == 0 ]]; then
  skip "kept: $(cut -d= -f1 "$STATE" | grep -v -e envfile -e git | sort -u | paste -sd, - || true) (add --tools to remove)"
else
  if in_state semgrep && has uv && ask "Remove semgrep (uv tool)?"; then
    run uv tool uninstall semgrep >/dev/null && ok "semgrep removed"
  fi
  if in_state gitleaks && ask "Remove gitleaks?"; then
    where=$(state_val gitleaks)
    if [[ $where == brew ]]; then run brew uninstall gitleaks >/dev/null && ok "gitleaks removed (brew)"
    elif [[ $where == "$HOME/.local/bin/gitleaks" && -f $where ]]; then run rm -f -- "$where"; ok "gitleaks removed"
    fi
  fi
  if in_state python && has uv && ask "Remove Python $(state_val python) installed by uv?"; then
    run uv python uninstall "$(state_val python)" >/dev/null && ok "python removed"
  fi
  if in_state uv && ask "Remove uv (also used by other projects?)"; then
    run rm -f -- "$HOME/.local/bin/uv" "$HOME/.local/bin/uvx"; ok "uv removed"
  fi
  [[ $DRY == 0 ]] && rm -f "$STATE"
fi
if in_state git; then
  skip "git repository kept (setup created it, but it holds your history): remove .git yourself only if you are sure"
fi

step "Done"
echo "  Run 'make setup' to set everything up again."
