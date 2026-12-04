# backend/

Python 3.12+ FastAPI API and ingestion worker (`procurement_app`), managed with uv.
Run commands from this folder or through the root `Makefile`:

```bash
uv sync --group dev        # or: make setup (from the repo root)
uv run pytest -q           # or: make ai-test
```

Layout and rules: `../AGENTS.md` and `../docs/architecture.md` section 3.
