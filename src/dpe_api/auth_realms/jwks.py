"""Key sets for verification: the DPE issuer's own keys, pinned keys and keys fetched from a customer IdP."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from .ssrf import Fetcher, SsrfError, discovery_url

PRIVATE_JWK_FIELDS = frozenset({"d", "p", "q", "dp", "dq", "qi", "oth", "k"})
KEY_TTL_SECONDS = 300.0
REFRESH_INTERVAL_SECONDS = 30.0
FAILURE_TTL_SECONDS = 15.0


def has_private_material(jwk: Any) -> bool:
    return not isinstance(jwk, dict) or any(field in jwk for field in PRIVATE_JWK_FIELDS)


def clean_keys(document: Any) -> list[dict[str, Any]]:
    """Public RSA keys of a JWKS document. A key with private fields or another type is dropped."""
    keys = document.get("keys") if isinstance(document, dict) else None
    if not isinstance(keys, list):
        raise SsrfError("key set is not valid")
    return [k for k in keys if isinstance(k, dict) and k.get("kty") == "RSA" and not has_private_material(k)]


def fetch_jwks(fetcher: Fetcher, url: str) -> list[dict[str, Any]]:
    return clean_keys(fetcher.get_json(url))


def discover_jwks_uri(fetcher: Fetcher, issuer: str) -> str:
    """The ``jwks_uri`` of an issuer's discovery document, which must name the same issuer."""
    document = fetcher.get_json(discovery_url(issuer))
    if not isinstance(document, dict) or str(document.get("issuer", "")).rstrip("/") != issuer.rstrip("/"):
        raise SsrfError("discovery document does not match the issuer")
    uri = document.get("jwks_uri")
    if not isinstance(uri, str) or not uri:
        raise SsrfError("discovery document has no jwks_uri")
    return uri


class KeyCache:
    """Caches key sets for a few minutes, keyed by realm id.

    - A token whose ``kid`` is not in the cached set triggers one refetch, at most once per ``refresh_interval`` per
      key, so an IdP key rotation is picked up at once and unknown kids cannot force a fetch per request.
    - A failed fetch is remembered for ``failure_ttl`` seconds and fails fast, so an IdP outage does not turn every
      request into a slow outbound call.
    """

    def __init__(self, ttl: float = KEY_TTL_SECONDS, clock: Callable[[], float] = time.monotonic,
                 refresh_interval: float = REFRESH_INTERVAL_SECONDS, failure_ttl: float = FAILURE_TTL_SECONDS) -> None:
        self._ttl = ttl
        self._refresh_interval = refresh_interval
        self._failure_ttl = failure_ttl
        self._clock = clock
        self._items: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._failures: dict[str, float] = {}
        self._lock = threading.Lock()

    def get(self, key: str, fetch: Callable[[], list[dict[str, Any]]], kid: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            now = self._clock()
            hit = self._items.get(key)
            if hit is not None and now - hit[0] < self._ttl:
                known = kid is None or any(k.get("kid") == kid for k in hit[1])
                if known or now - hit[0] < self._refresh_interval:
                    return hit[1]
            failed = self._failures.get(key)
            if failed is not None and now - failed < self._failure_ttl:
                if hit is not None and now - hit[0] < self._ttl:
                    return hit[1]
                raise SsrfError("key set is temporarily unavailable")
        try:
            keys = fetch()
        except Exception:
            with self._lock:
                self._failures[key] = self._clock()
            raise
        with self._lock:
            self._items[key] = (self._clock(), keys)
            self._failures.pop(key, None)
        return keys


class StaticKeys:
    """Adapter for ``PyJwtVerifier``: ``get(issuer)`` returns the keys produced by ``source`` (never cached)."""

    def __init__(self, source: Callable[[], list[dict[str, Any]]]) -> None:
        self._source = source

    def get(self, issuer: str) -> list[dict[str, Any]]:
        return self._source()
