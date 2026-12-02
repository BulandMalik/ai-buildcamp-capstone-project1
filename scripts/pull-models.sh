#!/usr/bin/env bash
# Pull the models named in backend/.env into Ollama (bundled container or native install).
set -euo pipefail
cd "$(dirname "$0")/.."
[[ -f .env && -f backend/.env ]] || { echo "Missing .env or backend/.env: run make setup" >&2; exit 1; }
set -a; source .env; source backend/.env; set +a
if [[ "${PROCUREMENT_LLM_PROVIDER:-}" != "ollama" && "${PROCUREMENT_EMBEDDING_PROVIDER:-}" != "ollama" ]]; then
  echo "No provider is set to ollama in .env; nothing to pull."; exit 0
fi
models=$(printf '%s\n' "$PROCUREMENT_CHAT_MODEL" "$PROCUREMENT_VISION_MODEL" "$PROCUREMENT_EMBEDDING_MODEL" | sort -u)
for m in $models; do
  echo "==> pulling $m"
  if [[ "${COMPOSE_FILE:-}" == *compose.ollama.yml* ]]; then
    docker compose exec -T ollama ollama pull "$m"
  else
    ollama pull "$m"
  fi
done
