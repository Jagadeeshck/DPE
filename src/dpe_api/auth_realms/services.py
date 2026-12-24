"""Collaborators shared by the realm authenticator and the /v1/auth routes. Tests replace them through
``get_realm_services``: the signer, the secret store, the fetcher, the rate limiter and the clock."""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from dpe.secrets import SecretResolver, parse_dev_mode
from dpe_store.models import SecretRef
from dpe_store.models_ext import PLATFORM_SECRET_SCOPE

from .jwks import KeyCache
from .mfa import ReplayGuard
from .secret_store import AwsSecretsManagerWriter, DevEnvSecretWriter, SecretStore, SecretWriter, parse_secret_ref
from .ssrf import Fetcher, SafeFetcher
from .tokens import ACCESS_TTL_SECONDS, REFRESH_TTL_SECONDS, SigningKeyManager

DEV_DEFAULT_ISSUER = "http://localhost:8000"
MAX_ACCESS_TTL_SECONDS = 3600


class RateLimiter:
    """Sliding-window limiter per key (the client address). It lives in this process: with several API replicas each
    replica counts on its own, so the effective limit is ``limit`` times the replica count. The per-account lockout is
    persisted and does not have this limit."""

    def __init__(self, limit: int = 20, window: float = 60.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit
        self.window = window
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        return hits

    def retry_after(self, key: str) -> int | None:
        """Seconds to wait when ``key`` is over the limit, else None."""
        with self._lock:
            now = self._clock()
            hits = self._prune(key, now)
            if len(hits) < self.limit:
                return None
            return max(1, int(self.window - (now - hits[0])) + 1)

    def hit(self, key: str) -> None:
        with self._lock:
            now = self._clock()
            self._prune(key, now).append(now)
            if len(self._hits) > 10_000:
                for stale in [k for k, v in self._hits.items() if not v or now - v[-1] >= self.window]:
                    del self._hits[stale]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class RealmServices:
    repo: Any
    signer: SigningKeyManager
    secrets: SecretStore
    fetcher: Fetcher
    limiter: RateLimiter
    clock: Callable[[], datetime] = _utcnow
    issuer: str | None = None
    access_ttl: int = ACCESS_TTL_SECONDS
    refresh_ttl: int = REFRESH_TTL_SECONDS
    replay: ReplayGuard = field(default_factory=ReplayGuard)
    key_cache: KeyCache = field(default_factory=KeyCache)


def _int_env(env: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(env.get(name, ""))
    except ValueError:
        return default
    return value if low <= value <= high else default


def build_realm_services(repo: Any, resolver: SecretResolver, env: Mapping[str, str] | None = None) -> RealmServices:
    source = os.environ if env is None else env
    dev_mode = parse_dev_mode(source)
    writers: dict[str, SecretWriter] = {}
    if dev_mode:
        writers["env"] = DevEnvSecretWriter()
    default_backend = source.get("DPE_AUTH_SECRET_BACKEND") or ("env" if dev_mode else "aws-secretsmanager")
    if default_backend == "aws-secretsmanager":
        writers["aws-secretsmanager"] = AwsSecretsManagerWriter(region=source.get("AWS_REGION"))
    store = SecretStore(resolver, writers, default_backend)
    ref_text = source.get("DPE_AUTH_SIGNING_KEY_REF", "").strip()
    ref: SecretRef | None = parse_secret_ref(ref_text, PLATFORM_SECRET_SCOPE) if ref_text else None
    issuer = (source.get("DPE_AUTH_ISSUER", "").strip().rstrip("/")) or (DEV_DEFAULT_ISSUER if dev_mode else None)
    signer = SigningKeyManager(repo.platform.signing_keys, store, _utcnow, ref, dev_mode)
    return RealmServices(
        repo=repo,
        signer=signer,
        secrets=store,
        fetcher=SafeFetcher(),
        limiter=RateLimiter(),
        issuer=issuer,
        access_ttl=_int_env(source, "DPE_AUTH_ACCESS_TTL_SECONDS", ACCESS_TTL_SECONDS, 60, MAX_ACCESS_TTL_SECONDS),
        refresh_ttl=_int_env(source, "DPE_AUTH_REFRESH_TTL_SECONDS", REFRESH_TTL_SECONDS, 300, 30 * 86400),
    )
