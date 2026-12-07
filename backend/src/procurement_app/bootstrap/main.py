"""Process entry points.

API:    uvicorn procurement_app.bootstrap.main:create_app --factory
Worker: python -m procurement_app.bootstrap.worker
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from procurement_app.bootstrap.container import Container, build_container
from procurement_app.bootstrap.http import create_http_app
from procurement_app.bootstrap.migrations import migrate_database
from procurement_app.bootstrap.telemetry import configure_logging
from procurement_app.diagram.adapters.inbound.http import diagram_router
from procurement_app.library.adapters.inbound.http import library_router
from procurement_app.qa.adapters.inbound.chat import chat_router


def create_app(container: Container | None = None) -> FastAPI:
    c = container or build_container()
    configure_logging(c.settings.log_level)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Runs when the server starts, not when the app object is built, so building the
        # app (and the tests that do) never needs a database.
        migrate_database(str(c.settings.database_url), c.settings.migrations_dir)
        c.library.pool.open(wait=True, timeout=30)
        try:
            c.library.check_embedding_model.execute()  # logs an ERROR on a model mismatch
            yield
        finally:
            c.library.pool.close()

    lib = c.library
    library = library_router(
        upload=lib.upload,
        list_documents=lib.list_documents,
        get_document=lib.get_document,
        get_file=lib.get_file,
        delete_document=lib.delete_document,
        retry_document=lib.retry_document,
        list_elements=lib.list_elements,
        max_upload_bytes=c.settings.max_upload_bytes,
    )
    chat = chat_router(c.qa.assistant)
    diagram = diagram_router(c.diagram.ask_region)
    return create_http_app(
        cors_origins=c.settings.cors_origins,
        allowed_hosts=c.settings.allowed_hosts,
        routers=(library, diagram, chat),
        telemetry=c.telemetry,
        lifespan=lifespan,
    )
