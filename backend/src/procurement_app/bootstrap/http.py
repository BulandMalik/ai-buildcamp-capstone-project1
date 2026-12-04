"""FastAPI app assembly: mounts each context's routers under /api.

The app_tid middleware binds one application transaction id per request (from the
web client's `X-App-Tid` header, or `traceparent`, or new), returns it in the
response header, and records HTTP KPIs.

There is no login (single user, local), so two guards stop other websites from using the
user's browser against the API: only known `Host` names are served (DNS rebinding), and
state-changing requests started by another site are rejected (cross-site uploads).
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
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


LOCAL_HOSTS = ("localhost", "127.0.0.1")  # always served, whatever `allowed_hosts` says
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_SAME_ORIGIN_SITES = frozenset({"same-origin", "none"})


def is_cross_site(
    method: str, sec_fetch_site: str | None, origin: str | None, allowed_origins: Sequence[str]
) -> bool:
    """True for a state-changing request that a page on another site made the browser send.

    Browsers set `Sec-Fetch-Site` and pages cannot forge it, so `same-origin` and `none`
    pass as they are (behind nginx the app's own `Origin`, e.g. http://localhost:8080, need
    not be listed). Otherwise a present `Origin` must be one of `allowed_origins`. A request
    with neither header (curl, scripts) does not come from a web page and passes.
    """
    if method in _SAFE_METHODS or sec_fetch_site in _SAME_ORIGIN_SITES:
        return False
    if origin is not None:
        return origin not in allowed_origins
    return sec_fetch_site is not None


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    # Route template relative to /api (e.g. "/documents/{document_id}"), never the raw
    # URL, so ids do not end up in metric labels.
    return str(getattr(route, "path", "unmatched"))


def create_http_app(
    *,
    cors_origins: list[str],
    allowed_hosts: Sequence[str] = (),
    routers: tuple[APIRouter, ...] = (),
    telemetry: Telemetry | None = None,
    lifespan: Callable[[FastAPI], AbstractAsyncContextManager[None]] | None = None,
) -> FastAPI:
    """Build the API from routers that each context's inbound adapter provides.

    `allowed_hosts` adds `Host` names to LOCAL_HOSTS; any other host gets a 400.
    `lifespan` runs at startup and shutdown (open pools, run migrations). It only runs
    when the server starts the app, so tests that skip it need no database.
    """
    t = telemetry or NoopTelemetry()
    app = FastAPI(title="Procurement App", version=__version__, lifespan=lifespan)

    # Starlette runs the middleware added last first: host check, CORS, app_tid and
    # KPIs, then this cross-site check, which answers before the body is read.
    @app.middleware("http")
    async def reject_cross_site(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        headers = request.headers
        if is_cross_site(
            request.method, headers.get("sec-fetch-site"), headers.get("origin"), cors_origins
        ):
            return JSONResponse(
                {"detail": "requests from other websites are not allowed"}, status_code=403
            )
        return await call_next(request)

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
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[*LOCAL_HOSTS, *allowed_hosts])
    for router in (_health_router(), *routers):
        app.include_router(router, prefix="/api")
    return app
