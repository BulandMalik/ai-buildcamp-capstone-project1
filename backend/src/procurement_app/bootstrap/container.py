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

# Standard-library decorator that makes a plain class immutable and generates __init__,
# __eq__ and __repr__ from its annotated fields.
from dataclasses import dataclass

# The validated configuration (environment variables and backend/.env).
from procurement_app.bootstrap.settings import Settings

# The concrete KPI exporter for now: writes JSON log lines. Only bootstrap may import it.
from procurement_app.bootstrap.telemetry import JsonLogTelemetry

# The port (interface) that use cases depend on. The container stores an implementation of it.
from procurement_app.shared.telemetry import Telemetry


# Holds the wired-up dependencies for the whole app. Built once at startup.
# frozen=True: fields cannot be reassigned after creation. slots=True: no per-object __dict__.
@dataclass(frozen=True, slots=True)
class Container:
    # Validated settings, available to anything that needs configuration.
    settings: Settings
    # One telemetry instance, shared by every use case and adapter that records KPIs.
    telemetry: Telemetry
    # Phase 1+: one field per context, e.g. library: LibraryModule, qa: QaModule.


# Composition root entry point: creates the adapters and returns the container.
# Pass a Settings object in tests to avoid reading the real environment.
def build_container(settings: Settings | None = None) -> Container:
    # Final build-plan phase: OtelTelemetry when PROCUREMENT_OTEL_ENABLED=true.
    # Settings() reads the environment when no Settings object is given.
    return Container(settings=settings or Settings(), telemetry=JsonLogTelemetry())
