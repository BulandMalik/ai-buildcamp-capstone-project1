#!/usr/bin/env bash
# Create every .env from its .env.example if missing (root, backend, frontend, db),
# then fill empty local secrets in the root .env. Existing values are never changed,
# and no value is printed.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
for dir in . backend frontend db; do
  if [ -f "$dir/.env.example" ] && [ ! -f "$dir/.env" ]; then
    cp "$dir/.env.example" "$dir/.env" && chmod 600 "$dir/.env"
    if [ "$dir" = . ]; then echo "created .env"; else echo "created $dir/.env"; fi
  fi
done

hex() { openssl rand -hex "$1"; }

set_if_empty() {
  local key="$1" value="$2"
  if grep -qE "^${key}=.+" .env; then
    return
  fi
  if grep -qE "^${key}=" .env; then
    # Replace the empty assignment in place (portable across GNU and BSD sed).
    awk -v k="$key" -v v="$value" 'BEGIN{FS=OFS="="} $1==k && $2=="" {print k "=" v; next} {print}' \
      .env > .env.tmp && mv .env.tmp .env
  else
    printf '%s=%s\n' "$key" "$value" >> .env
  fi
  echo "generated ${key}"
}

set_if_empty LANGFUSE_DB_PASSWORD "$(hex 16)"
set_if_empty LANGFUSE_CLICKHOUSE_PASSWORD "$(hex 16)"
set_if_empty LANGFUSE_REDIS_PASSWORD "$(hex 16)"
set_if_empty LANGFUSE_MINIO_PASSWORD "$(hex 16)"
set_if_empty LANGFUSE_SALT "$(hex 16)"
set_if_empty LANGFUSE_ENCRYPTION_KEY "$(hex 32)"
set_if_empty LANGFUSE_NEXTAUTH_SECRET "$(hex 32)"
set_if_empty LANGFUSE_ADMIN_PASSWORD "$(hex 12)"
set_if_empty LANGFUSE_PROJECT_PUBLIC_KEY "pk-lf-$(hex 16)"
set_if_empty LANGFUSE_PROJECT_SECRET_KEY "sk-lf-$(hex 24)"
chmod 600 .env
echo "Done. The Langfuse admin password is LANGFUSE_ADMIN_PASSWORD in the root .env (open it yourself; AI tools are blocked from every .env)."
