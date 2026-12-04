# syntax=docker/dockerfile:1.7
# One Dockerfile, two targets: `api` (small, no PyTorch) and `worker` (Docling + PyTorch).
# Build context is the repo root (see docker-compose.yml), so db/migrations can be copied in.
ARG PYTHON_VERSION=3.12

FROM python:${PYTHON_VERSION}-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH"
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
RUN useradd --uid 10001 --create-home app && mkdir -p /data/blobs && chown app /data/blobs
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock backend/README.md ./
COPY db/migrations ./db/migrations

# ---------- API ----------
FROM base AS api
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY backend/src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev
USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2).status != 200)"
CMD ["uvicorn", "procurement_app.bootstrap.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]

# ---------- Worker ----------
FROM base AS worker
# Shared libs needed by Docling's image/OCR stack.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && apt-get clean
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --extra worker --no-install-project
COPY backend/src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --extra worker
# Download Docling layout/table models at build time so runtime needs no internet.
RUN docling-tools models download -o /opt/docling-models
ENV DOCLING_ARTIFACTS_PATH=/opt/docling-models HF_HUB_OFFLINE=1
USER app
CMD ["python", "-m", "procurement_app.bootstrap.worker"]
