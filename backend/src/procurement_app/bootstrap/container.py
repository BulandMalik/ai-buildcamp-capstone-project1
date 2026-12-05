"""Composition root: build adapters from Settings and wire use cases per context.

The only module that imports concrete adapters, and the only place where one
context's published use case is handed to another context's port, e.g.:

    search = SearchPassages(embedder, vectors, keywords, chunks, documents)  # library
    files = DocumentFiles(document_repo, blob_store)                         # library
    ask_region = AskAboutRegion(files=files, renderer=..., vision=...)       # diagram
    llm = build_chat_model(settings)
    assistant = LangGraphAssistant(                                          # qa
        llm=llm, scope=LlmScopeClassifier(llm), passages=search,
        catalog=ListDocuments(document_repo), regions=ask_region,
        telemetry=telemetry,
        callbacks_for=TraceCallbacks(settings, [ModelKpiCallback(telemetry, provider)]),
    )
"""

from __future__ import annotations

import sys

# Standard-library decorator that makes a plain class immutable and generates __init__,
# __eq__ and __repr__ from its annotated fields.
from dataclasses import dataclass
from typing import Any

# Connection pool for Postgres (psycopg 3). Built closed: nothing connects until `open()`.
from psycopg import Connection
from psycopg_pool import ConnectionPool

# The validated configuration (environment variables and backend/.env).
from procurement_app.bootstrap.settings import Settings

# The concrete KPI exporter for now: writes JSON log lines. Only bootstrap may import it.
from procurement_app.bootstrap.telemetry import JsonLogTelemetry

# Library context: adapters and use cases wired together below.
# The parser runs Docling in a child process; this module never imports Docling itself.
from procurement_app.library.adapters.outbound.docling.isolated import IsolatedParser
from procurement_app.library.adapters.outbound.docling.options import docling_options
from procurement_app.library.adapters.outbound.local.blob_store import LocalBlobStore
from procurement_app.library.adapters.outbound.pdfium.inspector import PdfiumInspector
from procurement_app.library.adapters.outbound.postgres.documents import PgDocumentRepository
from procurement_app.library.adapters.outbound.postgres.elements import PgElementRepository
from procurement_app.library.adapters.outbound.postgres.job_queue import PgJobQueue
from procurement_app.library.application.documents import (
    DeleteDocument,
    GetDocument,
    GetDocumentFile,
    ListDocuments,
    ListElements,
    UploadDocument,
)
from procurement_app.library.application.ingestion import ProcessNextJob

# The port (interface) that use cases depend on. The container stores an implementation of it.
from procurement_app.shared.telemetry import Telemetry


# The Library context's use cases plus the connection pool they share.
# `pool` is closed until the API lifespan or the worker calls `pool.open()`.
@dataclass(frozen=True, slots=True)
class LibraryModule:
    pool: ConnectionPool[Connection[Any]]
    upload: UploadDocument
    list_documents: ListDocuments
    get_document: GetDocument
    get_file: GetDocumentFile
    delete_document: DeleteDocument
    list_elements: ListElements
    process_next_job: ProcessNextJob


def build_library(settings: Settings, telemetry: Telemetry) -> LibraryModule:
    # autocommit: every adapter statement is its own transaction (see the adapters).
    pool: ConnectionPool[Connection[Any]] = ConnectionPool(
        str(settings.database_url),
        kwargs={"autocommit": True, "connect_timeout": 10},
        min_size=1,
        max_size=8,
        timeout=15,
        open=False,
    )
    documents = PgDocumentRepository(pool)
    queue = PgJobQueue(pool, settings.stale_after_s, max_attempts=settings.job_max_attempts)
    blobs = LocalBlobStore(settings.blob_dir)
    elements = PgElementRepository(pool)
    # Raises UnsupportedOcrEngineError (a clear startup error) for OCR engines the parser
    # cannot run yet (vision_llm, azure_document_intelligence).
    parser = IsolatedParser(
        docling_options(
            settings.ocr_mode.value, settings.ocr_engine.value, settings.formula_enrichment
        ),
        command=[sys.executable, "-m", "procurement_app.bootstrap.parse_child"],
        timeout_s=settings.parse_timeout_s,
        log_level=settings.log_level,
    )
    return LibraryModule(
        pool=pool,
        upload=UploadDocument(
            documents,
            blobs,
            queue,
            PdfiumInspector(),
            telemetry,
            max_bytes=settings.max_upload_bytes,
            max_pages=settings.max_pages,
        ),
        list_documents=ListDocuments(documents),
        get_document=GetDocument(documents),
        get_file=GetDocumentFile(documents, blobs),
        delete_document=DeleteDocument(documents, blobs),
        list_elements=ListElements(documents, elements),
        process_next_job=ProcessNextJob(
            documents,
            queue,
            parser,
            elements,
            blobs,
            telemetry,
            max_attempts=settings.job_max_attempts,
        ),
    )


# Holds the wired-up dependencies for the whole app. Built once at startup.
# frozen=True: fields cannot be reassigned after creation. slots=True: no per-object __dict__.
@dataclass(frozen=True, slots=True)
class Container:
    # Validated settings, available to anything that needs configuration.
    settings: Settings
    # One telemetry instance, shared by every use case and adapter that records KPIs.
    telemetry: Telemetry
    # One field per context: library now, qa (phase 4) and diagram (phase 6) later.
    library: LibraryModule


# Composition root entry point: creates the adapters and returns the container.
# Pass a Settings object in tests to avoid reading the real environment.
def build_container(settings: Settings | None = None) -> Container:
    # Final build-plan phase: OtelTelemetry when PROCUREMENT_OTEL_ENABLED=true.
    # Settings() reads the environment when no Settings object is given.
    settings = settings or Settings()
    telemetry = JsonLogTelemetry()
    return Container(
        settings=settings, telemetry=telemetry, library=build_library(settings, telemetry)
    )
