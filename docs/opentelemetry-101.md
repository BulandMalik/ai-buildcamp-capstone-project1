# OpenTelemetry 101

A reference for how traces flow from the browser to a search UI, and which libraries and
tools fit each stage. For this project's decisions see `architecture.md` (sections 11.4 and
the decision log, rows 13 and 14) and `build-plan.md` (Phase 11).

**Project status:** OpenTelemetry is not wired in yet. Today every log line, SQL comment and
Langfuse trace carries the `app_tid`, which is already a W3C trace id. Phase 11 (last) adds
the OTel SDK, Collector, Prometheus and Grafana. See [section 8](#8-how-this-maps-to-this-project).

## 1. What it is

OpenTelemetry (OTel) is an open, vendor-neutral standard plus SDKs for producing telemetry:
**traces**, **metrics** and **logs**. You instrument the code once and can send the data to
any compatible backend (Jaeger, Grafana Tempo, Langfuse, a commercial product) without
changing the application.

## 2. Core concepts

| Term | Meaning |
|---|---|
| **Trace** | One whole transaction, such as one document upload. Identified by a trace id (32 hex characters). |
| **Span** | One unit of work inside a trace: an HTTP request, a DB query, a parse step. Has a span id, a parent span id, start and end time, attributes (key/value pairs), events and a status. |
| **Context propagation** | Passing the trace id and parent span id from one service to the next, using the `traceparent` header. |
| **API and SDK** | The API is what your code calls to create spans. The SDK is the implementation: it samples, batches and exports. |
| **Sampler** | Decides per trace whether spans are recorded. Default is `ParentBased`: follow the caller's decision. |
| **Exporter** | Sends finished spans, metrics or logs over OTLP (the OpenTelemetry Protocol, gRPC or HTTP). |
| **Collector** | Optional separate process: receives OTLP, batches, filters or samples, and forwards to one or more backends. |
| **Backend and UI** | Stores the data and lets you search and view it. |

Metrics (counters and histograms, such as this project's KPIs) and logs use the same pipeline,
but metrics are aggregates. Identifiers such as `app_tid` belong in traces and logs, never
in metric labels.

## 3. `traceparent` and sampling

`traceparent` is the W3C Trace Context header. It has four dash-separated fields:

```
00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01
version - trace id (32 hex) - parent span id (16 hex) - flags
```

| Field | Meaning |
|---|---|
| version | `00`, the only version in use. |
| trace id | Same for every span in the trace. In this project it equals `app_tid`. |
| parent span id | The caller's span. The receiving service creates its spans as children of it. A new one is generated per request. |
| flags | Bit 0 is the **sampled** flag. |

- `01` (sampled): the SDK records spans and hands them to the exporter.
- `00` (not sampled): spans are dropped. The trace id still travels, so logs and SQL comments
  still carry it. Only the span tree in the tracing UI is missing.

The decision is made once, at the start of the trace (the root), and every downstream
service that uses `ParentBased` sampling follows it. The flag does not send anything by
itself: an exporter must be configured, or sampled spans go nowhere.

## 4. The path from browser to trace UI

```mermaid
flowchart LR
  B["Browser<br/>web SDK or manual traceparent"] -->|"traceparent"| N["nginx"]
  N --> A["API<br/>FastAPI + OTel SDK"]
  A -->|"job row carries trace id"| W["Worker<br/>Docling + OTel SDK"]
  A --> PG[("Postgres")]
  W --> PG
  W --> LLM["Azure OpenAI / Ollama"]
  A -->|"OTLP"| C["OTel Collector"]
  W -->|"OTLP"| C
  C --> S["Storage<br/>Tempo or Jaeger"]
  S --> UI["Grafana or Jaeger UI<br/>search and view traces"]
```

Browsers usually cannot send OTLP straight to a collector (CORS, exposing an endpoint), so
browser spans typically go through the API or a proxy. A simpler option, and what the
frontend does today, is to send only the `traceparent` header and let the backend create
the spans.

## 5. One upload as a trace

Illustrative flow. Upload is built in Phase 5; the worker picks up the trace id from the
`jobs` row.

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as API
  participant DB as Postgres
  participant W as Worker
  B->>A: POST /api/documents (traceparent: trace 4bf9…4736, span S1)
  A->>DB: INSERT documents and jobs (child span of S1)
  A-->>B: 202 Accepted
  W->>DB: claim job (same trace id)
  W->>W: parse PDF with Docling (span)
  W->>DB: UPDATE documents status=failed (span)
```

The tree you would see in the UI for a failing upload:

```
trace 4bf9…4736
└─ browser: POST /api/documents
   └─ api: POST /api/documents
      ├─ postgres: INSERT documents
      └─ postgres: INSERT jobs
   └─ worker: process job (same trace)
      ├─ docling: parse PDF            ERROR: ParseError
      └─ postgres: UPDATE documents status=failed
```

Every span has its own span id. They share the trace id only because the caller passes the
same `appTid` to related calls (see `frontend/src/api.ts`).

## 6. Searching traces

A user reports "Upload failed (ref 4bf9…4736)". The ref is the trace id.

| Tool | Query | Result |
|---|---|---|
| Any trace UI | Trace ID: `4bf92f3577b34da6a3ce929d0e0e4736` | The full tree, failing span highlighted |
| Jaeger UI | Service: `procurement-api`, Tags: `error=true` | All failed API requests |
| Grafana Tempo (TraceQL) | `{ resource.service.name = "procurement-api" && status = error }` | The same failures, in Tempo's query language |
| Logs today | search for `4bf92f3577b34da6a3ce929d0e0e4736` in the JSON logs | Every log line of that transaction |

## 7. Library and tool options for each stage

Names are the common options at the time of writing. Check each project's documentation
for current status, because maturity differs by language and signal.

### 7.1 Instrumentation: API, SDK, exporter and auto-instrumentation

| Language | API and SDK | OTLP exporter | Auto-instrumentation |
|---|---|---|---|
| **Python** | `opentelemetry-api`, `opentelemetry-sdk` | `opentelemetry-exporter-otlp` (gRPC and HTTP), or `opentelemetry-exporter-otlp-proto-http` | `opentelemetry-distro` with the `opentelemetry-instrument` command; per library: `opentelemetry-instrumentation-fastapi`, `-psycopg`, `-httpx`, `-logging` |
| **Go** | `go.opentelemetry.io/otel`, `go.opentelemetry.io/otel/sdk` | `.../exporters/otlp/otlptrace/otlptracehttp` or `otlptracegrpc` | No runtime agent; wrap libraries, such as `.../contrib/instrumentation/net/http/otelhttp` and `otelgrpc`. An eBPF-based auto-instrumentation project also exists |
| **JavaScript / TypeScript (Node)** | `@opentelemetry/sdk-node` | `@opentelemetry/exporter-trace-otlp-http` | `@opentelemetry/auto-instrumentations-node` |
| **JavaScript (browser / web)** | `@opentelemetry/sdk-trace-web`, `@opentelemetry/context-zone` | `@opentelemetry/exporter-trace-otlp-http` | `@opentelemetry/instrumentation-fetch`, `@opentelemetry/instrumentation-document-load` |
| **Java** | `opentelemetry-sdk` | included in the SDK distribution | OpenTelemetry Java agent (`-javaagent`), Spring Boot starter |
| **.NET** | `OpenTelemetry`, `OpenTelemetry.Extensions.Hosting` | `OpenTelemetry.Exporter.OpenTelemetryProtocol` | `OpenTelemetry.Instrumentation.AspNetCore`, `.Http`, `.SqlClient` |
| **Rust** | `opentelemetry`, `opentelemetry_sdk` | `opentelemetry-otlp` | `tracing-opentelemetry` bridges the `tracing` crate |
| **Ruby** | `opentelemetry-sdk` | `opentelemetry-exporter-otlp` | `opentelemetry-instrumentation-all` |
| **PHP** | `open-telemetry/sdk` | `open-telemetry/exporter-otlp` | extension plus per-framework packages |

Notes:
- Browser support is less mature than the server SDKs, adds bundle size, and needs the OTLP
  endpoint to allow CORS. Sending only `traceparent` and tracing on the server avoids this.
- Without an SDK you can still take part in a trace: parse and forward the `traceparent`
  header (as `frontend/src/api.ts` and `shared/telemetry.py` do).

### 7.2 Collector and agents

| Option | Notes |
|---|---|
| **OpenTelemetry Collector** (core and contrib distributions) | The standard choice. Receivers (OTLP and many others), processors (`batch`, `memory_limiter`, attribute edits, `tail_sampling` in contrib), exporters to most backends. |
| **Grafana Alloy** | Grafana's distribution of the Collector; also handles Prometheus-style scraping and logs. |
| **Vendor agents** | Datadog Agent and Elastic Agent accept OTLP, so the SDK can send to them directly. |
| **No collector** | SDKs export straight to the backend. Fine for local development; a Collector is better once you need batching, retries, filtering or several backends. |

### 7.3 Storage and UI backends

| Type | Options |
|---|---|
| **Traces, self-hosted** | **Jaeger** (own UI; v2 is built on the Collector), **Grafana Tempo** (object-storage backed, queried with TraceQL in Grafana), **Zipkin**, **SigNoz** (traces, metrics and logs in one UI, ClickHouse-backed) |
| **Metrics** | **Prometheus** (scrapes or receives OTLP), Mimir or Thanos for long-term storage |
| **Logs** | **Loki** (search by `app_tid`), Elasticsearch or OpenSearch |
| **Dashboards** | **Grafana** (one UI over Tempo, Prometheus and Loki) |
| **All-in-one for local dev** | `grafana/otel-lgtm` image (Collector, Prometheus, Tempo, Loki and Grafana in one container); Jaeger all-in-one |
| **Managed / commercial** | Grafana Cloud, Honeycomb, Datadog, New Relic, Dynatrace, Splunk Observability Cloud, Azure Monitor / Application Insights (`azure-monitor-opentelemetry` for Python), AWS X-Ray (via AWS Distro for OpenTelemetry), Google Cloud Trace |

### 7.4 LLM-specific tracing

| Option | Notes |
|---|---|
| **OTel GenAI semantic conventions** | Standard attribute names for model calls (model, tokens, latency). |
| **Langfuse** | Self-hosted, LLM traces and evals, accepts OTel traces. Used here through the LangChain callback handler with `trace_id = app_tid`. |
| **Arize Phoenix** | LLM observability built on OTel and the OpenInference conventions; self-hostable. |
| **OpenLLMetry (Traceloop)** and **OpenInference** | Instrumentation packages that emit spans for OpenAI, LangChain and LangGraph calls. |

## 8. How this maps to this project

| Stage | Today | Planned (Phase 11, `build-plan.md`) |
|---|---|---|
| Trace id | `app_tid`, created by the browser, W3C-compatible | unchanged; OTel trace id = `app_tid` |
| Browser | sends `X-App-Tid` and `traceparent` (flags always `01`) | unchanged, or a web SDK if browser spans are wanted |
| API and worker | middleware binds `app_tid`; JSON logs, SQL comments, Langfuse carry it; `traceparent` flags are ignored | `OtelTelemetry` adapter (OTel Python SDK, OTLP export), selected by `PROCUREMENT_OTEL_ENABLED`; only `bootstrap/` changes |
| Collector | none | OpenTelemetry Collector in `compose.monitoring.yml` |
| Storage and UI | log files; Langfuse for LLM traces | Prometheus and Grafana for KPI dashboards; optional Loki (logs by `app_tid`) and Tempo (HTTP and DB spans); Langfuse stays the place for LLM traces |

The plan is metrics-first: the KPI catalog in `shared/kpis.py` becomes OTel instruments
exported to Prometheus. Span trees in Tempo are optional in the same phase.

Suggested starting set if span tracing is added (a suggestion, not a decision):
`opentelemetry-sdk` with the OTLP HTTP exporter and the FastAPI, psycopg and httpx
instrumentation packages in the API and worker; OpenTelemetry Collector (contrib) in
`compose.monitoring.yml`; the `grafana/otel-lgtm` image for local development, or Tempo and
Grafana in the compose profile; Langfuse unchanged for LLM traces.
