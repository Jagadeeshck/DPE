"""HMAC-SHA256 signature for the DataObs incident webhook: header value ``sha256=<hex>`` over the raw body."""
from __future__ import annotations

import hashlib
import hmac

PREFIX = "sha256="


def sign(key: bytes, body: bytes) -> str:
    return PREFIX + hmac.new(key, body, hashlib.sha256).hexdigest()


def verify(key: bytes, body: bytes, header: str | None) -> bool:
    """Constant-time check. A missing or malformed header is simply invalid."""
    if not header or not header.startswith(PREFIX) or not key:
        return False
    return hmac.compare_digest(sign(key, body), header)
