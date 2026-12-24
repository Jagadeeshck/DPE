"""SSRF-safe fetching of OIDC discovery documents and JWKS. The URL is tenant-controlled.

Rules: https only, no credentials in the URL, every resolved address must be globally routable (private, loopback,
link-local including the cloud metadata address, unique local, CGNAT and reserved ranges are refused, IPv6-mapped
IPv4 addresses are checked as IPv4), the connection goes to the address that was checked (no second DNS lookup), no
redirects, a response size limit, a per-socket time limit, a total deadline per fetch (a drip-feeding endpoint
cannot hold a thread), a short negative cache for failed fetches and a cap on concurrent fetches. Errors carry a
fixed text, never the URL or the response.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import ssl
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol
from urllib.parse import urlsplit

from dpe_api.governance.servicenow.hosts import address_blocked

MAX_BYTES = 1_000_000
TIMEOUT_SECONDS = 5.0
DEADLINE_SECONDS = 10.0  # total time for one fetch; DPE_AUTH_FETCH_DEADLINE_SECONDS
NEGATIVE_TTL_SECONDS = 15.0  # a failed fetch of a URL fails fast for this long
MAX_NEGATIVE_ENTRIES = 1000
MAX_CONCURRENT_FETCHES = 8
CHUNK_BYTES = 16_384
Resolver = Callable[[str, int], list[str]]
# (host, ip, port, path, per-socket timeout, max bytes, deadline as a monotonic time) -> (status, body)
Transport = Callable[[str, str, int, str, float, int, float], tuple[int, bytes]]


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


def _transport(host: str, ip: str, port: int, path: str, timeout: float, max_bytes: int,
               deadline: float) -> tuple[int, bytes]:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SsrfError("fetch timed out")
    conn = _PinnedHTTPSConnection(host, ip, port, min(timeout, remaining))
    try:
        conn.request("GET", path, headers={"Accept": "application/json", "Host": host, "User-Agent": "dpe-auth"})
        response = conn.getresponse()
        body = b""
        while len(body) <= max_bytes:
            if time.monotonic() >= deadline:
                raise SsrfError("fetch timed out")
            chunk = response.read(min(CHUNK_BYTES, max_bytes + 1 - len(body)))
            if not chunk:
                break
            body += chunk
        return response.status, body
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
        deadline: float = DEADLINE_SECONDS,
        negative_ttl: float = NEGATIVE_TTL_SECONDS,
        max_concurrent: int = MAX_CONCURRENT_FETCHES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._resolver = resolver or _resolve
        self._transport = transport or _transport
        self._timeout = timeout
        self._max_bytes = max_bytes
        self._deadline = deadline
        self._negative_ttl = negative_ttl
        self._clock = clock
        self._slots = threading.BoundedSemaphore(max_concurrent)
        self._failed: dict[str, float] = {}  # url -> time of the failure
        self._lock = threading.Lock()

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

    def _recently_failed(self, url: str) -> bool:
        with self._lock:
            failed = self._failed.get(url)
            if failed is None:
                return False
            if self._clock() - failed < self._negative_ttl:
                return True
            del self._failed[url]
            return False

    def _remember_failure(self, url: str) -> None:
        with self._lock:
            now = self._clock()
            if len(self._failed) >= MAX_NEGATIVE_ENTRIES:
                self._failed = {u: t for u, t in self._failed.items() if now - t < self._negative_ttl}
            if len(self._failed) < MAX_NEGATIVE_ENTRIES:
                self._failed[url] = now

    def get_json(self, url: str) -> Any:
        host, port, path, ip = self.check(url)
        if self._recently_failed(url):
            raise SsrfError("fetch failed")
        if not self._slots.acquire(blocking=False):
            raise SsrfError("too many fetches")
        try:
            return self._fetch(host, ip, port, path)
        except SsrfError:
            self._remember_failure(url)
            raise
        finally:
            self._slots.release()

    def _fetch(self, host: str, ip: str, port: int, path: str) -> Any:
        started = self._clock()
        deadline = time.monotonic() + self._deadline
        try:
            status, body = self._transport(host, ip, port, path, self._timeout, self._max_bytes, deadline)
        except SsrfError:
            raise
        except Exception:
            raise SsrfError("fetch failed") from None
        if self._clock() - started > self._deadline:
            raise SsrfError("fetch timed out")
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
