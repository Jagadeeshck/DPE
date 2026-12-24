"""TOTP and recovery codes. The TOTP seed lives behind a ``SecretRef``; recovery codes are stored as hashes only."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
from collections.abc import Iterable

import pyotp

from dpe_store.models import SecretRef

from .secret_store import SecretStore

TOTP_INTERVAL = 30
TOTP_WINDOW = 1
RECOVERY_CODE_COUNT = 10
ISSUER_LABEL = "DPE"


def new_totp_secret() -> str:
    return pyotp.random_base32()


def provisioning_uri(secret: str, account: str) -> str:
    return pyotp.TOTP(secret, interval=TOTP_INTERVAL).provisioning_uri(name=account, issuer_name=ISSUER_LABEL)


def current_step(now: float) -> int:
    return int(now // TOTP_INTERVAL)


def match_totp(secret: str, code: object, now: float) -> int | None:
    """The time step whose code equals ``code`` within one step either side of ``now``, or None."""
    if not isinstance(code, str) or not code.isdigit() or len(code) != 6:
        return None
    totp = pyotp.TOTP(secret, interval=TOTP_INTERVAL)
    found: int | None = None
    for step in range(current_step(now) - TOTP_WINDOW, current_step(now) + TOTP_WINDOW + 1):
        if hmac.compare_digest(totp.at(step * TOTP_INTERVAL), code):
            found = step
    return found


class ReplayGuard:
    """Remembers the last time steps accepted per user (in process), so one code is never used twice.
    With several API replicas each keeps its own memory, so a code could be replayed once against another replica
    inside its 90 second window. The failure counter and lockout are persisted and still apply."""

    def __init__(self) -> None:
        self._used: dict[str, set[int]] = {}
        self._lock = threading.Lock()

    def consume(self, user_id: str, step: int, now: float) -> bool:
        with self._lock:
            used = {s for s in self._used.get(user_id, set()) if s >= current_step(now) - 2 * TOTP_WINDOW - 1}
            if step in used:
                self._used[user_id] = used
                return False
            used.add(step)
            self._used[user_id] = used
            return True


def new_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> list[str]:
    return [f"{secrets.token_hex(5)}-{secrets.token_hex(5)}" for _ in range(count)]


def _normal(code: str) -> str:
    return code.strip().lower().replace("-", "")


def hash_recovery_code(code: str) -> str:
    return hashlib.sha256(_normal(code).encode("utf-8")).hexdigest()


def consume_recovery_code(hashes: Iterable[str], code: object) -> list[str] | None:
    """The remaining hashes when ``code`` matches one of them (that one is removed), else None."""
    if not isinstance(code, str) or not code.strip():
        return None
    candidate = hash_recovery_code(code)
    remaining = list(hashes)
    hit = None
    for index, stored in enumerate(remaining):
        if hmac.compare_digest(stored, candidate):
            hit = index
    if hit is None:
        return None
    del remaining[hit]
    return remaining


def store_totp_secret(store: SecretStore, tenant_id: str, user_id: str, secret: str) -> SecretRef:
    ref = store.ref_for(tenant_id, "totp", user_id)
    store.write(ref, secret)
    return ref
