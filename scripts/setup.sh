#!/usr/bin/env bash
# One-time developer setup for procurement-app (macOS, Linux, Windows via WSL2).
#
#   make setup            check, install what is missing (asks first), configure, verify
#   make setup ARGS=--yes            same, without questions
#   make setup ARGS=--check          only report what is installed or missing
#   make setup ARGS=--skip-verify    skip the final test and security run
#   make unsetup                     undo it (see scripts/unsetup.sh)
#
# Safe to run again: every step checks first and skips work that is already done.
# It never prints secrets and never edits model credentials in .env (you do that).
set -euo pipefail
cd "$(dirname "$0")/.."

YES=0 CHECK=0 VERIFY=1
for arg in "$@"; do
  case "$arg" in
    --yes|-y) YES=1 ;;
    --check) CHECK=1 ;;
    --skip-verify) VERIFY=0 ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

NODE_MAJOR_MIN=20
PY_MIN="3.12"
GITLEAKS_VERSION="8.28.0"          # pinned; bump deliberately
export PATH="$HOME/.local/bin:$PATH"

if [[ -t 1 ]]; then B=$'\e[1m' G=$'\e[32m' Y=$'\e[33m' R=$'\e[31m' N=$'\e[0m'; else B= G= Y= R= N=; fi
step() { printf '\n%s==> %s%s\n' "$B" "$1" "$N"; }
ok()   { printf '  %s✓%s %s\n' "$G" "$N" "$1"; }
warn() { printf '  %s!%s %s\n' "$Y" "$N" "$1"; }
bad()  { printf '  %s✗%s %s\n' "$R" "$N" "$1"; }
has()  { command -v "$1" >/dev/null 2>&1; }
ask()  { # ask "question" -> 0 if yes
  [[ $YES == 1 ]] && return 0
  [[ -t 0 ]] || { warn "not interactive; rerun with --yes to allow: $1"; return 1; }
  read -r -p "  $1 [y/N] " reply; [[ $reply == [yY]* ]]
}

# What this script installed, so `make unsetup` removes only that (git-ignored).
STATE=.setup-state
record() { [[ $CHECK == 1 ]] && return 0; grep -qxF "$1" "$STATE" 2>/dev/null || echo "$1" >> "$STATE"; }

OS="$(uname -s)"; ARCH="$(uname -m)"
MISSING=()

# ---------------------------------------------------------------- 1. prerequisites
step "Checking prerequisites ($OS $ARCH)"
if [[ $OS == MINGW* || $OS == MSYS* || $OS == CYGWIN* ]]; then
  bad "Native Windows shells are not supported. Use WSL2 (Ubuntu) and run this there."; exit 1
fi

if has git; then ok "git $(git --version | awk '{print $3}')"; else bad "git missing"; MISSING+=(git); fi

if has docker && docker compose version >/dev/null 2>&1; then
  ok "docker $(docker --version | awk '{print $3}' | tr -d ,) with compose $(docker compose version --short)"
  docker info >/dev/null 2>&1 || warn "Docker is installed but not running: start Docker Desktop / the docker service"
else
  bad "Docker with the compose plugin is missing: install Docker Desktop (macOS/Windows) or Docker Engine (Linux)"
  MISSING+=(docker)
fi

if has node && [[ $(node -p 'process.versions.node.split(".")[0]') -ge $NODE_MAJOR_MIN ]]; then
  ok "node $(node --version)"
else
  bad "Node.js >= $NODE_MAJOR_MIN missing (22 LTS recommended): https://nodejs.org or 'brew install node@22' or nvm"
  MISSING+=(node)
fi

if has uv; then
  ok "uv $(uv --version | awk '{print $2}')"
elif [[ $CHECK == 0 ]] && ask "Install uv (Python package manager) from astral.sh?"; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  if has uv; then ok "uv installed"; record "uv=installer"; else bad "uv install failed"; MISSING+=(uv); fi
else
  bad "uv missing: https://docs.astral.sh/uv/getting-started/installation/"; MISSING+=(uv)
fi

# Python comes from uv (it downloads $PY_MIN+ if the system one is older).
if has uv; then
  if py="$(uv python find ">=$PY_MIN" 2>/dev/null)"; then
    ok "python $("$py" -c 'import sys;print(sys.version.split()[0])') (via uv)"
  elif [[ $CHECK == 0 ]]; then
    uv python install "$PY_MIN" && ok "python $PY_MIN installed by uv" && record "python=$PY_MIN"
  else warn "python >= $PY_MIN not found (uv will install it)"; fi
fi

# ---------------------------------------------------------------- 2. security tools
step "Checking security scanners (used by make ai-security and the security agent)"
if has gitleaks; then
  ok "gitleaks $(gitleaks version 2>/dev/null)"
elif [[ $CHECK == 0 ]] && ask "Install gitleaks $GITLEAKS_VERSION?"; then
  if [[ $OS == Darwin ]] && has brew; then
    brew install gitleaks && record "gitleaks=brew"
  else
    case "$OS-$ARCH" in
      Linux-x86_64) plat=linux_x64 ;; Linux-aarch64|Linux-arm64) plat=linux_arm64 ;;
      Darwin-x86_64) plat=darwin_x64 ;; Darwin-arm64) plat=darwin_arm64 ;;
      *) plat="" ;;
    esac
    if [[ -n $plat ]]; then
      tmp="$(mktemp -d)"; base="https://github.com/gitleaks/gitleaks/releases/download/v$GITLEAKS_VERSION"
      file="gitleaks_${GITLEAKS_VERSION}_${plat}.tar.gz"
      curl -fsSL -o "$tmp/$file" "$base/$file"
      curl -fsSL -o "$tmp/sums.txt" "$base/gitleaks_${GITLEAKS_VERSION}_checksums.txt"
      if (cd "$tmp" && grep " $file\$" sums.txt | { has sha256sum && sha256sum -c - || shasum -a 256 -c -; } >/dev/null); then
        mkdir -p "$HOME/.local/bin" && tar -xzf "$tmp/$file" -C "$HOME/.local/bin" gitleaks
        ok "gitleaks installed to ~/.local/bin (checksum verified)"
        record "gitleaks=$HOME/.local/bin/gitleaks"
      else
        bad "gitleaks checksum mismatch; not installed"; MISSING+=(gitleaks)
      fi
      rm -rf "$tmp"
    else
      bad "no gitleaks build for $OS $ARCH"; MISSING+=(gitleaks)
    fi
  fi
else
  warn "gitleaks missing (secret scanning is skipped until installed)"
fi

if has semgrep; then
  ok "semgrep $(semgrep --version 2>/dev/null | head -1)"
elif [[ $CHECK == 0 ]] && has uv; then
  # A uv tool, not a dev dependency: its own dependencies would pollute pip-audit.
  uv tool install --quiet semgrep && ok "semgrep installed as a uv tool" && record "semgrep=uv-tool"
else
  warn "semgrep missing (uv tool install semgrep)"
fi

if has gh; then
  if gh auth status >/dev/null 2>&1; then ok "gh $(gh --version | head -1 | awk '{print $3}') (logged in)"
  else warn "gh installed but not logged in: run 'gh auth login' (needed by the PR agent)"; fi
else
  warn "GitHub CLI missing (PR agent opens draft PRs with it): https://cli.github.com"
fi

if [[ $CHECK == 1 ]]; then
  step "Check only"
  if ((${#MISSING[@]})); then bad "missing: ${MISSING[*]}"; exit 1; fi
  ok "all required tools present"; exit 0
fi
if ((${#MISSING[@]})); then
  bad "Install these first, then rerun: ${MISSING[*]}"; exit 1
fi

# ---------------------------------------------------------------- 3. dependencies
step "Installing project dependencies"
uv sync --project backend --group dev --quiet && ok "backend Python dependencies (backend/.venv, from backend/uv.lock)"
npm --prefix frontend ci --no-audit --no-fund --silent && ok "frontend dependencies (frontend/node_modules)"

# ---------------------------------------------------------------- 4. configuration
step "Configuring"
for f in .env backend/.env frontend/.env db/.env; do [[ -f $f ]] || record "envfile=$f"; done
scripts/gen-local-secrets.sh | sed 's/^/  /'
if grep -qE '^PROCUREMENT_LLM_PROVIDER=azure_openai' backend/.env \
   && grep -qE '^PROCUREMENT_AZURE_OPENAI_API_KEY=$' backend/.env; then
  warn "Azure OpenAI is the default provider but its key is empty. Open backend/.env yourself and set"
  warn "PROCUREMENT_AZURE_OPENAI_ENDPOINT, PROCUREMENT_AZURE_OPENAI_API_KEY and deployment names"
  warn "(not needed before build-plan phase 2b; AI tools are blocked from reading .env)."
else
  ok "model provider settings present in backend/.env"
fi

if [[ -d .git ]]; then
  ok "git repository exists"
elif ask "Initialise a git repository on branch main with an initial commit?"; then
  git init -q -b main && git add -A && git commit -qm "Phase 0: scaffold" && ok "git repo created (main)"
  record "git=initialised"
fi

python3 .ai/tools/sync.py --check >/dev/null 2>&1 && ok "AI agent files in sync" \
  || { python3 .ai/tools/sync.py >/dev/null && ok "AI agent files regenerated (make ai-sync)"; }

if grep -q '"model": *"[^"]*"' .ai/models.json 2>/dev/null; then
  warn "Check the 'cursor' block in .ai/models.json matches models you have in Cursor, then make ai-sync"
fi

# ---------------------------------------------------------------- 5. verify
if [[ $VERIFY == 1 ]]; then
  step "Verifying (make ai-test, make ai-security)"
  make --no-print-directory ai-test >/tmp/procurement-setup-test.log 2>&1 \
    && ok "ai-test passed" || { bad "ai-test failed: see /tmp/procurement-setup-test.log"; exit 1; }
  make --no-print-directory ai-security >/tmp/procurement-setup-security.log 2>&1 \
    && ok "ai-security passed" || warn "ai-security reported findings or missing scanners: see /tmp/procurement-setup-security.log"
fi

step "Done"
cat <<EOF
  Next:
    1. Edit backend/.env yourself: Azure OpenAI endpoint, key, deployment names (phase 2b+).
       Env files: .env (shared, compose), backend/.env, frontend/.env, db/.env.
    2. make up                 # core stack, then open http://127.0.0.1:8080
    3. In Cursor: restart, type / in Agent chat, check ship-feature and the five agents.
    4. Start phase 1 with the Command line in docs/build-plan.md.
  If a tool installed to ~/.local/bin is not found later, add it to PATH:
    export PATH="\$HOME/.local/bin:\$PATH"
EOF
