"""FastAPI app assembly: mounts each context's routers under /api.

The app_tid middleware binds one application transaction id per request (from the
web client's `X-App-Tid` header, or `traceparent`, or new), returns it in the
response header, and records HTTP KPIs.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from procurement_app import __version__
from procurement_app.shared import kpis
from procurement_app.shared.telemetry import (
    APP_TID_HEADER,
    NoopTelemetry,
    Telemetry,
    app_tid_from_headers,
    bind_app_tid,
)


class HealthResponse(BaseModel):
    status: str
    version: str


def _health_router() -> APIRouter:
    router = APIRouter(tags=["health"])

    @router.get("/health")
    def health() -> HealthResponse:
        return HealthResponse(status="ok", version=__version__)

    return router


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    # Route template relative to /api (e.g. "/documents/{document_id}"), never the raw
    # URL, so ids do not end up in metric labels.
    return str(getattr(route, "path", "unmatched"))


def create_http_app(
    *,
    cors_origins: list[str],
    routers: tuple[APIRouter, ...] = (),
    telemetry: Telemetry | None = None,
) -> FastAPI:
    """Build the API from routers that each context's inbound adapter provides."""
    t = telemetry or NoopTelemetry()
    app = FastAPI(title="Procurement App", version=__version__)

    @app.middleware("http")
    async def app_tid_and_kpis(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        tid = app_tid_from_headers(
            request.headers.get(APP_TID_HEADER), request.headers.get("traceparent")
        )
        with bind_app_tid(tid):
            start = time.perf_counter()
            status = 500
            try:
                response = await call_next(request)
                status = response.status_code
            finally:
                labels = {"route": _route_template(request), "method": request.method}
                t.count(kpis.HTTP_REQUESTS, status_class=f"{status // 100}xx", **labels)
                t.observe(kpis.HTTP_DURATION, time.perf_counter() - start, **labels)
            response.headers[APP_TID_HEADER] = tid
            return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", APP_TID_HEADER, "traceparent"],
        expose_headers=[APP_TID_HEADER],
    )
    for router in (_health_router(), *routers):
        app.include_router(router, prefix="/api")
    return app
