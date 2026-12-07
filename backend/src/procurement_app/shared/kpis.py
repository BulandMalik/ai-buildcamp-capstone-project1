"""The KPI catalog: every counter and histogram the app records, in one place.

Exporters reject labels a KPI does not declare, so names and labels cannot drift.
Dashboards and alerts (final build-plan phase) are built from this list.
Outcome values: "success" | "failure", or a more specific result where listed.
"""

from __future__ import annotations

from procurement_app.shared.telemetry import Kpi, KpiKind

C, H = KpiKind.COUNTER, KpiKind.HISTOGRAM
CALL = frozenset({"outcome", "error_type"})


def _kpi(name: str, kind: KpiKind, unit: str, desc: str, *labels: str) -> Kpi:
    extra = CALL if kind is C and "outcome" in labels else frozenset()
    return Kpi(f"procurement.{name}", kind, unit, desc, frozenset(labels) | extra)


# ---- HTTP (API inbound adapter)
HTTP_REQUESTS = _kpi("http.requests", C, "1", "API requests", "route", "method", "status_class")
HTTP_DURATION = _kpi("http.duration", H, "s", "API request duration", "route", "method")

# ---- Library: upload and ingestion
UPLOADS = _kpi("documents.uploads", C, "1", "accepted | duplicate | rejected", "outcome")
RETRIES = _kpi("documents.retries", C, "1", "accepted | rejected", "outcome")
INGEST_STAGE_RUNS = _kpi(
    "ingestion.stage.runs", C, "1", "parse/enrich/chunk/embed/index runs", "stage", "outcome"
)
INGEST_STAGE_DURATION = _kpi("ingestion.stage.duration", H, "s", "Stage duration", "stage")
INGEST_PAGES = _kpi("ingestion.pages", C, "1", "Pages parsed", "ocr")
INGEST_ELEMENTS = _kpi(
    "ingestion.elements", C, "1", "Elements stored by the parser", "kind", "source"
)
INGEST_FIGURES = _kpi("ingestion.figures", C, "1", "Figures enriched", "outcome")
JOBS = _kpi("jobs", C, "1", "Worker jobs: success | failure | retried", "kind", "outcome")

# ---- Models (any provider)
MODEL_CALLS = _kpi("model.calls", C, "1", "Model API calls", "provider", "role", "outcome")
MODEL_DURATION = _kpi("model.duration", H, "s", "Model call duration", "provider", "role")
MODEL_TOKENS = _kpi(
    "model.tokens", C, "{token}", "Tokens by direction", "provider", "role", "direction"
)

# ---- Retrieval
SEARCHES = _kpi("retrieval.searches", C, "1", "hit | empty | failure", "outcome")
SEARCH_DURATION = _kpi("retrieval.duration", H, "s", "Hybrid search duration")
VECTOR_OPS = _kpi("vector_index.ops", C, "1", "Vector store operations", "store", "op", "outcome")

# ---- Assistant
QUESTIONS = _kpi(
    "assistant.questions",
    C,
    "1",
    "cited | general | library | not_found | refused | failure",
    "engine",
    "outcome",
)
QUESTION_DURATION = _kpi("assistant.duration", H, "s", "Question to final answer", "engine")
SCOPE = _kpi("assistant.scope", C, "1", "Scope decisions by topic", "topic")
TOOL_CALLS = _kpi("assistant.tool_calls", C, "1", "Agent tool calls", "tool", "outcome")
CITATION_GATE = _kpi("assistant.citation_gate", C, "1", "passed | replaced | refused", "result")
REGION_QUESTIONS = _kpi("diagram.questions", C, "1", "Diagram-mode questions", "outcome")

CATALOG: tuple[Kpi, ...] = tuple(v for v in list(globals().values()) if isinstance(v, Kpi))
