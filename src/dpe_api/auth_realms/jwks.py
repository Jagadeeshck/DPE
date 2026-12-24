"""Key sets for verification: the DPE issuer's own keys, pinned keys and keys fetched from a customer IdP."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from .ssrf import Fetcher, SsrfError, discovery_url

PRIVATE_JWK_FIELDS = frozenset({"d", "p", "q", "dp", "dq", "qi", "oth", "k"})
KEY_TTL_SECONDS = 300.0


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
    """Caches key sets for a few minutes, keyed by realm id. An unknown ``kid`` is the caller's reason to refresh."""

    def __init__(self, ttl: float = KEY_TTL_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl = ttl
        self._clock = clock
        self._items: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._lock = threading.Lock()

    def get(self, key: str, fetch: Callable[[], list[dict[str, Any]]]) -> list[dict[str, Any]]:
        with self._lock:
            hit = self._items.get(key)
            if hit is not None and self._clock() - hit[0] < self._ttl:
                return hit[1]
        keys = fetch()
        with self._lock:
            self._items[key] = (self._clock(), keys)
        return keys


class StaticKeys:
    """Adapter for ``PyJwtVerifier``: ``get(issuer)`` returns the keys produced by ``source`` (never cached)."""

    def __init__(self, source: Callable[[], list[dict[str, Any]]]) -> None:
        self._source = source

    def get(self, issuer: str) -> list[dict[str, Any]]:
        return self._source()
