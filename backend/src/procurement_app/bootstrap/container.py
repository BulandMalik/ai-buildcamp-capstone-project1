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
from procurement_app.bootstrap.catalog import LibraryCatalog
from procurement_app.bootstrap.chat_models import build_chat_model
from procurement_app.bootstrap.model_endpoints import build_embedder, build_vision_model
from procurement_app.bootstrap.observability import TraceCallbacks
from procurement_app.bootstrap.settings import QaEngine, Settings, VectorStoreKind

# The concrete KPI exporter for now: writes JSON log lines. Only bootstrap may import it.
from procurement_app.bootstrap.telemetry import JsonLogTelemetry, ModelKpiCallback

# Diagram context: the region-question use case.
from procurement_app.diagram.application.ask_region import AskAboutRegion

# Library context: adapters and use cases wired together below.
# The parser runs Docling in a child process; this module never imports Docling itself.
from procurement_app.library.adapters.outbound.docling.isolated import IsolatedParser
from procurement_app.library.adapters.outbound.docling.options import docling_options
from procurement_app.library.adapters.outbound.local.blob_store import LocalBlobStore
from procurement_app.library.adapters.outbound.pdfium.inspector import PdfiumInspector
from procurement_app.library.adapters.outbound.pdfium.renderer import PdfiumRenderer
from procurement_app.library.adapters.outbound.pgvector.vector_index import PgVectorIndex
from procurement_app.library.adapters.outbound.postgres.chunks import PgChunkRepository
from procurement_app.library.adapters.outbound.postgres.documents import PgDocumentRepository
from procurement_app.library.adapters.outbound.postgres.elements import PgElementRepository
from procurement_app.library.adapters.outbound.postgres.job_queue import PgJobQueue
from procurement_app.library.adapters.outbound.postgres.keywords import PgKeywordIndex
from procurement_app.library.application.documents import (
    DeleteDocument,
    GetDocument,
    GetDocumentFile,
    ListDocuments,
    ListElements,
    RetryDocument,
    UploadDocument,
)
from procurement_app.library.application.embedding_check import CheckEmbeddingModel
from procurement_app.library.application.ingestion import ProcessNextJob
from procurement_app.library.application.published import (
    DocumentFiles,
    ListReadyDocuments,
    SearchPassages,
)
from procurement_app.qa.adapters.outbound.langchain_chat_model import LangChainChatModel
from procurement_app.qa.adapters.outbound.langgraph_assistant import LangGraphAssistant
from procurement_app.qa.adapters.outbound.llm_scope_classifier import LlmScopeClassifier

# Q&A context: the assistant port and the workflow engine.
from procurement_app.qa.application.ports import Assistant
from procurement_app.qa.application.workflow import WorkflowAssistant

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
    retry_document: RetryDocument
    list_elements: ListElements
    process_next_job: ProcessNextJob
    # Hybrid search over ready documents: handed to the qa context's port in phase 4.
    search_passages: SearchPassages
    # Run once at startup (API lifespan, worker) after the pool is open.
    check_embedding_model: CheckEmbeddingModel
    # Catalog view (title, revision, pages) of ready documents, for the qa context.
    list_ready: ListReadyDocuments
    # Where a ready document's PDF lives: handed to the diagram context's file locator port.
    files: DocumentFiles


# The Q&A context: one assistant, chosen by PROCUREMENT_QA_ENGINE.
@dataclass(frozen=True, slots=True)
class QaModule:
    assistant: Assistant


# The Diagram context: questions about a selected page region, answered by a vision model.
@dataclass(frozen=True, slots=True)
class DiagramModule:
    ask_region: AskAboutRegion


class UnsupportedVectorStoreError(ValueError):
    """The configured vector store has no adapter yet (or cannot run with this setup)."""


# The `vector(1024)` column of db/migrations/0003_chunks_vectors.sql.
PGVECTOR_DIMENSION = 1024


def build_vector_index(
    settings: Settings, pool: ConnectionPool[Connection[Any]], telemetry: Telemetry
) -> PgVectorIndex:
    """The VectorIndex adapter for `PROCUREMENT_VECTOR_STORE`. Milvus, FAISS and Qdrant
    arrive in build-plan phase 7; until then they stop startup with a clear error."""
    if settings.vector_store is not VectorStoreKind.PGVECTOR:
        raise UnsupportedVectorStoreError(
            f"vector store '{settings.vector_store.value}' is not available yet; "
            "use PROCUREMENT_VECTOR_STORE=pgvector"
        )
    if settings.embedding_dim != PGVECTOR_DIMENSION:
        raise UnsupportedVectorStoreError(
            f"the pgvector tables hold {PGVECTOR_DIMENSION}-dimensional vectors; "
            f"set PROCUREMENT_EMBEDDING_DIM={PGVECTOR_DIMENSION} (got {settings.embedding_dim})"
        )
    return PgVectorIndex(pool, telemetry, dimension=settings.embedding_dim)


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
    chunks = PgChunkRepository(pool)
    keywords = PgKeywordIndex(pool)
    vectors = build_vector_index(settings, pool, telemetry)
    embedder = build_embedder(settings, telemetry)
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
        retry_document=RetryDocument(documents, queue, telemetry),
        list_elements=ListElements(documents, elements),
        process_next_job=ProcessNextJob(
            documents,
            queue,
            parser,
            elements,
            blobs,
            chunks,
            vectors,
            keywords,
            embedder,
            telemetry,
            max_attempts=settings.job_max_attempts,
            chunk_max_chars=settings.chunk_max_chars,
            chunk_overlap_chars=settings.chunk_overlap_chars,
        ),
        search_passages=SearchPassages(
            embedder,
            vectors,
            keywords,
            chunks,
            documents,
            candidates=settings.retrieval_candidates,
            telemetry=telemetry,
        ),
        check_embedding_model=CheckEmbeddingModel(vectors, embedder),
        list_ready=ListReadyDocuments(documents),
        files=DocumentFiles(documents, blobs),
    )


def build_diagram(
    settings: Settings, library: LibraryModule, telemetry: Telemetry
) -> DiagramModule:
    """Region questions: Library's PDF locator and pdfium renderer, plus the vision model."""
    return DiagramModule(
        ask_region=AskAboutRegion(
            files=library.files,
            renderer=PdfiumRenderer(),
            vision=build_vision_model(settings, telemetry),
            dpi=settings.region_render_dpi,
            telemetry=telemetry,
        )
    )


def build_qa(
    settings: Settings,
    library: LibraryModule,
    diagram: DiagramModule,
    telemetry: Telemetry,
) -> QaModule:
    """The assistant. Engine `agent` (default): LangGraph with tools. Engine `workflow`: a
    fixed retrieve-then-answer pipeline. Both share the scope classifier, the search and the
    final citation gate, and both trace to Langfuse when it is enabled."""
    llm = build_chat_model(settings)
    callbacks = TraceCallbacks(settings, [ModelKpiCallback(telemetry, settings.llm_provider.value)])
    scope = LlmScopeClassifier(llm)
    catalog = LibraryCatalog(library.list_ready)
    if settings.qa_engine is QaEngine.WORKFLOW:
        return QaModule(
            WorkflowAssistant(
                model=LangChainChatModel(llm, callbacks),
                scope=scope,
                passages=library.search_passages,
                catalog=catalog,
                regions=diagram.ask_region,
                telemetry=telemetry,
            )
        )
    return QaModule(
        LangGraphAssistant(
            llm=llm,
            scope=scope,
            passages=library.search_passages,
            catalog=catalog,
            regions=diagram.ask_region,
            telemetry=telemetry,
            max_tool_rounds=settings.agent_max_tool_rounds,
            callbacks_for=callbacks,
        )
    )


# Holds the wired-up dependencies for the whole app. Built once at startup.
# frozen=True: fields cannot be reassigned after creation. slots=True: no per-object __dict__.
@dataclass(frozen=True, slots=True)
class Container:
    # Validated settings, available to anything that needs configuration.
    settings: Settings
    # One telemetry instance, shared by every use case and adapter that records KPIs.
    telemetry: Telemetry
    # One field per context.
    library: LibraryModule
    diagram: DiagramModule
    qa: QaModule


# Composition root entry point: creates the adapters and returns the container.
# Pass a Settings object in tests to avoid reading the real environment.
def build_container(settings: Settings | None = None) -> Container:
    # Final build-plan phase: OtelTelemetry when PROCUREMENT_OTEL_ENABLED=true.
    # Settings() reads the environment when no Settings object is given.
    settings = settings or Settings()
    telemetry = JsonLogTelemetry()
    library = build_library(settings, telemetry)
    diagram = build_diagram(settings, library, telemetry)
    return Container(
        settings=settings,
        telemetry=telemetry,
        library=library,
        diagram=diagram,
        qa=build_qa(settings, library, diagram, telemetry),
    )
