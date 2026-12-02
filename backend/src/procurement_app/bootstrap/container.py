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

from dataclasses import dataclass

from procurement_app.bootstrap.settings import Settings
from procurement_app.bootstrap.telemetry import JsonLogTelemetry
from procurement_app.shared.telemetry import Telemetry


@dataclass(frozen=True, slots=True)
class Container:
    settings: Settings
    telemetry: Telemetry  # one instance, passed to every use case and adapter
    # Phase 1+: one field per context, e.g. library: LibraryModule, qa: QaModule.


def build_container(settings: Settings | None = None) -> Container:
    # Final build-plan phase: OtelTelemetry when PROCUREMENT_OTEL_ENABLED=true.
    return Container(settings=settings or Settings(), telemetry=JsonLogTelemetry())
