"""Process entry points.

API:    uvicorn procurement_app.bootstrap.main:create_app --factory
Worker: python -m procurement_app.bootstrap.worker   (added in build-plan phase 1)
"""

from __future__ import annotations

from fastapi import FastAPI

from procurement_app.bootstrap.container import Container, build_container
from procurement_app.bootstrap.http import create_http_app
from procurement_app.bootstrap.telemetry import configure_logging


def create_app(container: Container | None = None) -> FastAPI:
    c = container or build_container()
    configure_logging(c.settings.log_level)
    # Phase 1+: pass each context's routers, e.g. library_router(c.library), qa_router(c.qa).
    return create_http_app(cors_origins=c.settings.cors_origins, telemetry=c.telemetry)
