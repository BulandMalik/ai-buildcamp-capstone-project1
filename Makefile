.PHONY: setup unsetup ai-test ai-security ai-sync ai-check secrets up up-all down logs pull-models dev-db dev-api dev-web test-integration test-parser eval

# ---- First-time setup ----
setup:        ## Check/install tools, install deps, create .env, verify (ARGS=--yes|--check|--skip-verify)
	@scripts/setup.sh $(ARGS)

unsetup:      ## Undo setup: stop stack, remove deps and caches; ARGS=--volumes|--env|--tools|--all|--dry-run
	@scripts/unsetup.sh $(ARGS)

# ---- AI pipeline gates (from the starter kit) ----
ai-test:      ## Lint, types, tests + coverage (Python; frontend if installed)
	@scripts/ai/test.sh

ai-security:  ## gitleaks, bandit, pip-audit, semgrep, npm audit
	@if [ -f backend/uv.lock ] && command -v uv >/dev/null; then \
		PATH="$$HOME/.local/bin:$$PATH" uv run --project backend --group dev scripts/ai/security.sh; \
	else scripts/ai/security.sh; fi

ai-sync:      ## Regenerate Cursor/Claude/VS Code/Codex agent wrappers from .ai/
	@python3 .ai/tools/sync.py

ai-check:     ## Fail if generated wrappers are out of date
	@python3 .ai/tools/sync.py --check

# ---- Stack ----
# `docker compose` reads COMPOSE_FILE from .env: core stack by default, add-ons opt-in.
COMPOSE := docker compose

secrets:      ## Create .env, backend/.env, frontend/.env, db/.env if missing; fill local secrets
	@scripts/gen-local-secrets.sh

up: secrets   ## Start the files listed in COMPOSE_FILE (default: db, api, web)
	$(COMPOSE) up -d --build

up-all: secrets ## Core stack + worker + Langfuse (ignores COMPOSE_FILE)
	COMPOSE_FILE=docker-compose.yml:compose.observability.yml $(COMPOSE) up -d --build

down:         ## Stop the stack (volumes are kept)
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f --tail=100

pull-models:  ## One-time model download into Ollama
	@scripts/pull-models.sh

# ---- Local dev ----
dev-db:       ## Only Postgres in Docker, published on localhost:5432
	$(COMPOSE) run -d --rm --name procurement-dev-db -p 127.0.0.1:5432:5432 db

dev-api:      ## API with reload on localhost:8000 (backend/.env + shared values from .env)
	scripts/with-dev-env.sh uv run uvicorn procurement_app.bootstrap.main:create_app --factory --reload --port 8000

dev-web:
	npm --prefix frontend run dev

test-integration: ## Tests that need Postgres and a model provider (stack must be up)
	scripts/with-dev-env.sh uv run pytest -m integration

test-parser:  ## Real Docling on the fixtures (slow; needs `uv sync --extra worker` and the model files)
	cd backend && uv run --extra worker pytest -m docling tests/docling

eval:         ## Golden sets against the API (ARGS="--api http://localhost:8080/api --set esd5581"); Langfuse experiment if enabled
	scripts/with-dev-env.sh uv run python -m procurement_app.evaluation.runner $(ARGS)
