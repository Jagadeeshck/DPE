"""SSRF-safe fetching of OIDC discovery documents and JWKS. The URL is tenant-controlled.

Rules: https only, no credentials in the URL, every resolved address must be globally routable (private, loopback,
link-local including the cloud metadata address, unique local, CGNAT and reserved ranges are refused, IPv6-mapped
IPv4 addresses are checked as IPv4), the connection goes to the address that was checked (no second DNS lookup), no
redirects, a response size limit and a time limit. Errors carry a fixed text, never the URL or the response.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import ssl
from collections.abc import Callable
from typing import Any, Protocol
from urllib.parse import urlsplit

from dpe_api.governance.servicenow.hosts import address_blocked

MAX_BYTES = 1_000_000
TIMEOUT_SECONDS = 5.0
Resolver = Callable[[str, int], list[str]]
Transport = Callable[[str, str, int, str, float, int], tuple[int, bytes]]


class SsrfError(Exception):
    """The target is not allowed or the fetch failed. The text is fixed and carries no URL."""


class Fetcher(Protocol):
    def get_json(self, url: str) -> Any: ...


def _resolve(host: str, port: int) -> list[str]:
    try:
        return sorted({str(info[4][0]) for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})
    except OSError:
        raise SsrfError("host could not be resolved") from None


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connects to a checked IP address, but verifies the certificate for the host name."""

    def __init__(self, host: str, ip: str, port: int, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self) -> None:
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)  # type: ignore[attr-defined]


def _transport(host: str, ip: str, port: int, path: str, timeout: float, max_bytes: int) -> tuple[int, bytes]:
    conn = _PinnedHTTPSConnection(host, ip, port, timeout)
    try:
        conn.request("GET", path, headers={"Accept": "application/json", "Host": host, "User-Agent": "dpe-auth"})
        response = conn.getresponse()
        return response.status, response.read(max_bytes + 1)
    finally:
        conn.close()


def check_url(url: object) -> tuple[str, int, str]:
    """Return ``(host, port, path)`` for an acceptable https URL. Raises ``SsrfError`` otherwise."""
    if not isinstance(url, str) or len(url) > 2048:
        raise SsrfError("url is not allowed")
    try:
        parts = urlsplit(url)
        port = parts.port or 443
    except ValueError:
        raise SsrfError("url is not allowed") from None
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.fragment:
        raise SsrfError("url is not allowed")
    path = parts.path or "/"
    return parts.hostname, port, path + (f"?{parts.query}" if parts.query else "")


class SafeFetcher:
    def __init__(
        self,
        resolver: Resolver | None = None,
        transport: Transport | None = None,
        timeout: float = TIMEOUT_SECONDS,
        max_bytes: int = MAX_BYTES,
    ) -> None:
        self._resolver = resolver or _resolve
        self._transport = transport or _transport
        self._timeout = timeout
        self._max_bytes = max_bytes

    def check(self, url: object) -> tuple[str, int, str, str]:
        """Validate the URL and the addresses it resolves to. Returns ``(host, port, path, ip)``."""
        host, port, path = check_url(url)
        try:
            literal = ipaddress.ip_address(host.strip("[]"))
            addresses = [str(literal)]
        except ValueError:
            addresses = self._resolver(host, port)
        if not addresses or any(address_blocked(a) for a in addresses):
            raise SsrfError("address is not allowed")
        return host, port, path, addresses[0]

    def get_json(self, url: str) -> Any:
        host, port, path, ip = self.check(url)
        try:
            status, body = self._transport(host, ip, port, path, self._timeout, self._max_bytes)
        except SsrfError:
            raise
        except Exception:
            raise SsrfError("fetch failed") from None
        if 300 <= status < 400:
            raise SsrfError("redirects are not followed")
        if status != 200:
            raise SsrfError("unexpected response")
        if len(body) > self._max_bytes:
            raise SsrfError("response is too large")
        try:
            return json.loads(body)
        except ValueError:
            raise SsrfError("response is not json") from None


def discovery_url(issuer: str) -> str:
    return issuer.rstrip("/") + "/.well-known/openid-configuration"
