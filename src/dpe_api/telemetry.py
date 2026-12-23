"""API request telemetry: one span and one metric sample per request, and request-scoped log context.

Spans carry the method, the route template (never the raw path, which can hold ids), the status code and the tenant
id. They never carry request bodies, headers or query strings. The tenant is filled in by ``tenant_ctx`` through
``dpe.telemetry.set_tenant`` after authentication; it is never read from the request.
"""
from __future__ import annotations

import logging
import time
from uuid import uuid4

from fastapi import FastAPI
from opentelemetry.trace import SpanKind
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from dpe.telemetry import bind_context, get_telemetry, init_telemetry

logger = logging.getLogger("dpe.api")


class TelemetryMiddleware:
    """Pure ASGI middleware (no body buffering). Telemetry failures never fail the request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        telemetry = get_telemetry()
        method = scope.get("method", "")
        request_id = uuid4().hex
        status = {"code": 500}
        start = time.perf_counter()

        async def _send(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message = {**message, "headers": [*message.get("headers", []),
                                                  (b"x-request-id", request_id.encode("ascii"))]}
            await send(message)

        with bind_context(request_id=request_id) as fields:
            with telemetry.span("http.request", {"http.request.method": method, "dpe.request_id": request_id},
                                kind=SpanKind.SERVER) as span:
                try:
                    await self.app(scope, receive, _send)
                finally:
                    route = getattr(scope.get("route"), "path", None) or "unmatched"
                    attributes = {"http.request.method": method, "http.route": route,
                                  "http.response.status_code": status["code"]}
                    if fields.get("tenant_id"):
                        attributes["dpe.tenant"] = fields["tenant_id"]
                    span.update_name(f"{method} {route}")
                    span.set_attributes(attributes)
                    metric_attributes = {k: v for k, v in attributes.items() if k != "dpe.tenant"}
                    telemetry.http_requests.add(1, metric_attributes)
                    telemetry.http_duration.record(time.perf_counter() - start, metric_attributes)
                    logger.info("request", extra={"http_method": method, "http_route": route,
                                                  "http_status": status["code"]})


def install_telemetry(app: FastAPI) -> None:
    """Set up telemetry for the API process and register the request middleware."""
    init_telemetry("dpe-api")
    app.add_middleware(TelemetryMiddleware)
