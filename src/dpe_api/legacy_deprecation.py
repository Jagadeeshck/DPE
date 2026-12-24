"""Deprecation headers for the unversioned MVP routes (requirement 21.1, rest-api-v1.yaml 1.5.0).

The legacy routes keep working for the default tenant. Each response carries ``Deprecation`` and ``Sunset`` so
callers can see the documented deprecation date and move to ``/v1``.
"""
from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send

LEGACY_DEPRECATION_DATE = "2027-06-30"
# RFC 8594 HTTP-date for LEGACY_DEPRECATION_DATE (a Wednesday).
LEGACY_SUNSET_HEADER = "Wed, 30 Jun 2027 00:00:00 GMT"
LEGACY_PREFIXES = frozenset({"projects", "blueprints", "policies", "audit", "deployments"})


def is_legacy_path(path: str) -> bool:
    return path.lstrip("/").split("/", 1)[0] in LEGACY_PREFIXES


class LegacyDeprecationMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_legacy_path(scope.get("path", "")):
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"deprecation", b"true"))
                headers.append((b"sunset", LEGACY_SUNSET_HEADER.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)
