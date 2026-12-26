"""Collaborators shared by the realm authenticator and the /v1/auth routes. Tests replace them through
``get_realm_services``: the signer, the secret store, the fetcher, the rate limiter and the clock."""
from __future__ import annotations

import ipaddress
import os
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from dpe.secrets import LOCAL_FILE_BACKEND, SecretResolver, parse_dev_mode
from dpe_store.models import SecretRef
from dpe_store.models_ext import PLATFORM_SECRET_SCOPE

from .jwks import KeyCache
from .mfa import ReplayGuard
from .secret_store import (
    AwsSecretsManagerWriter, DevEnvSecretWriter, LocalFileSecretWriter, SecretStore, SecretWriter, parse_secret_ref,
)
from .ssrf import DEADLINE_SECONDS, Fetcher, SafeFetcher
from .tokens import ACCESS_TTL_SECONDS, KEY_OVERLAP_SECONDS, REFRESH_TTL_SECONDS, SigningKeyManager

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


class AccountThrottle:
    """Progressive delays for failed sign-ins. Failures never hard-lock an account.

    Two counters, both in this process (with several replicas each counts alone) and both forgotten after
    ``QUIET_SECONDS`` without a failure:
    - per (account, source address): from ``SOURCE_FREE`` failures on, the next attempt from that address waits
      2^(n - SOURCE_FREE) seconds, up to ``MAX_SOURCE_DELAY``. A guessing client slows itself down.
    - per account, any address: from ``ACCOUNT_FREE`` failures on, every attempt waits 2^(n - ACCOUNT_FREE) seconds,
      up to ``MAX_ACCOUNT_DELAY``. This slows distributed guessing, and it is short on purpose: a stranger who
      fails on purpose can delay the real owner by at most that much, never lock the account out.
    The key is the account the identifier names, or the identifier itself when no account matches, so the answer
    does not tell an existing account from a missing one."""

    SOURCE_FREE = 5
    ACCOUNT_FREE = 10
    MAX_SOURCE_DELAY = 900
    MAX_ACCOUNT_DELAY = 30
    QUIET_SECONDS = 900.0

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._accounts: dict[str, tuple[int, float]] = {}
        self._sources: dict[tuple[str, str], tuple[int, float]] = {}
        self._lock = threading.Lock()

    def _live(self, entry: tuple[int, float] | None, now: float) -> tuple[int, float] | None:
        return entry if entry is not None and now - entry[1] < self.QUIET_SECONDS else None

    @staticmethod
    def _wait(entry: tuple[int, float] | None, free: int, cap: int, now: float) -> float:
        if entry is None or entry[0] < free:
            return 0.0
        return max(0.0, min(2 ** (entry[0] - free), cap) - (now - entry[1]))

    def retry_after(self, account: str, source: str) -> int | None:
        with self._lock:
            now = self._clock()
            wait = max(
                self._wait(self._live(self._sources.get((account, source)), now), self.SOURCE_FREE,
                           self.MAX_SOURCE_DELAY, now),
                self._wait(self._live(self._accounts.get(account), now), self.ACCOUNT_FREE,
                           self.MAX_ACCOUNT_DELAY, now),
            )
        return None if wait <= 0 else max(1, int(wait) + 1)

    def record_failure(self, account: str, source: str) -> int:
        """Count one failure. Returns the failures of the account in the current period."""
        with self._lock:
            now = self._clock()
            if len(self._accounts) > 10_000 or len(self._sources) > 10_000:
                self._accounts = {k: v for k, v in self._accounts.items() if self._live(v, now)}
                self._sources = {k: v for k, v in self._sources.items() if self._live(v, now)}
            count = (self._live(self._accounts.get(account), now) or (0, now))[0] + 1
            self._accounts[account] = (count, now)
            per_source = (self._live(self._sources.get((account, source)), now) or (0, now))[0] + 1
            self._sources[(account, source)] = (per_source, now)
            return count

    def record_success(self, account: str, source: str) -> None:
        with self._lock:
            self._sources.pop((account, source), None)
            self._accounts.pop(account, None)


class SessionCache:
    """Remembers for at most ``ttl`` seconds that a session was found live, so an authenticated request does not read
    the session, user and realm every time. Anything that ends sessions in this process calls ``clear``; another
    process learns within ``ttl`` seconds."""

    def __init__(self, ttl: float = 30.0) -> None:
        self.ttl = ttl
        self._items: dict[tuple[str, str], tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: tuple[str, str], now: float) -> Any | None:
        with self._lock:
            hit = self._items.get(key)
            if hit is None or not 0 <= now - hit[0] < self.ttl:
                self._items.pop(key, None)
                return None
            return hit[1]

    def put(self, key: tuple[str, str], now: float, value: Any) -> None:
        if self.ttl <= 0:
            return
        with self._lock:
            if len(self._items) > 10_000:
                self._items.clear()
            self._items[key] = (now, value)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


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
    throttle: AccountThrottle = field(default_factory=AccountThrottle)
    sessions: SessionCache = field(default_factory=SessionCache)
    # reverse proxies whose X-Forwarded-For is believed (DPE_TRUSTED_PROXIES); empty means the socket peer is used
    trusted_proxies: tuple[Any, ...] = ()

    def client_address(self, peer: str | None, forwarded_for: str | None) -> str:
        """The address the rate limiter counts. Behind a trusted proxy it is the right-most X-Forwarded-For entry
        that is not itself a trusted proxy; otherwise the socket peer. A client cannot spoof it by sending the
        header directly, because the header is read only when the peer is a trusted proxy."""
        address = peer or "unknown"
        if not self.trusted_proxies or not forwarded_for or not _in_networks(address, self.trusted_proxies):
            return address
        for hop in reversed([h.strip() for h in forwarded_for.split(",") if h.strip()][:32]):
            if not _in_networks(hop, self.trusted_proxies):
                return hop if _is_ip(hop) else address
        return address


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _in_networks(value: str, networks: tuple[Any, ...]) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return any(ip.version == net.version and ip in net for net in networks)


def parse_trusted_proxies(text: str | None) -> tuple[Any, ...]:
    """``DPE_TRUSTED_PROXIES``: comma-separated addresses or CIDR ranges. Invalid entries are ignored."""
    networks = []
    for item in (text or "").split(","):
        try:
            networks.append(ipaddress.ip_network(item.strip(), strict=False))
        except ValueError:
            continue
    return tuple(networks)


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
    elif default_backend == LOCAL_FILE_BACKEND:
        writers[LOCAL_FILE_BACKEND] = LocalFileSecretWriter()
    store = SecretStore(resolver, writers, default_backend)
    ref_text = source.get("DPE_AUTH_SIGNING_KEY_REF", "").strip()
    ref: SecretRef | None = parse_secret_ref(ref_text, PLATFORM_SECRET_SCOPE) if ref_text else None
    issuer = (source.get("DPE_AUTH_ISSUER", "").strip().rstrip("/")) or (DEV_DEFAULT_ISSUER if dev_mode else None)
    access_ttl = _int_env(source, "DPE_AUTH_ACCESS_TTL_SECONDS", ACCESS_TTL_SECONDS, 60, MAX_ACCESS_TTL_SECONDS)
    overlap = _int_env(source, "DPE_AUTH_KEY_OVERLAP_SECONDS", KEY_OVERLAP_SECONDS, 60, 7 * 86400)
    signer = SigningKeyManager(repo.platform.signing_keys, store, _utcnow, ref, dev_mode, overlap, access_ttl)
    return RealmServices(
        repo=repo,
        signer=signer,
        secrets=store,
        fetcher=SafeFetcher(deadline=float(_int_env(source, "DPE_AUTH_FETCH_DEADLINE_SECONDS",
                                                    int(DEADLINE_SECONDS), 1, 120))),
        limiter=RateLimiter(),
        issuer=issuer,
        access_ttl=access_ttl,
        sessions=SessionCache(float(_int_env(source, "DPE_AUTH_SESSION_CACHE_SECONDS", 30, 0, 30))),
        trusted_proxies=parse_trusted_proxies(source.get("DPE_TRUSTED_PROXIES")),
        refresh_ttl=_int_env(source, "DPE_AUTH_REFRESH_TTL_SECONDS", REFRESH_TTL_SECONDS, 300, 30 * 86400),
    )
