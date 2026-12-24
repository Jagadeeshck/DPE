"""DPE-signed access tokens (RS256, 15 minutes), opaque refresh tokens and signing-key rotation.

The private key PEM lives in the secret that a platform-scoped ``SecretRef`` names. It is resolved inside
``SigningKeyManager.sign`` only and never stored, cached or logged. The public half is published at the JWKS
endpoint. Rotation installs a new active key; the old key stays in the JWKS as ``retiring`` until ``retire_after``.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from dpe_store.models import SecretRef
from dpe_store.models_ext import PLATFORM_SECRET_SCOPE, SigningKey
from dpe_store.protocol import ConflictError

from .secret_store import SecretStore

ACCESS_TTL_SECONDS = 900
REFRESH_TTL_SECONDS = 86400
PENDING_TTL_SECONDS = 300
KEY_OVERLAP_SECONDS = 3600
PLATFORM_AUDIENCE = "dpe-platform"
DEV_SIGNING_KEY_NAME = "DPE_DEV_AUTH_SIGNING_KEY"
REFRESH_PREFIX = "rt1"
PLATFORM_REFRESH_PREFIX = "rtp"


def tenant_audience(tenant_id: str) -> str:
    return f"dpe-tenant-{tenant_id}"


class SigningUnavailable(Exception):
    """No signing key can be used (not configured, or the secret cannot be resolved)."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _int_b64(value: int) -> str:
    return _b64(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def public_jwk_from_pem(pem: str) -> dict[str, str]:
    """The public JWK (with ``kid`` = RFC 7638 thumbprint) of a PEM RSA private key. Nothing private is returned."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    try:
        key = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
    except Exception:
        raise SigningUnavailable("signing key is not a valid PEM private key") from None
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
        raise SigningUnavailable("signing key must be RSA with at least 2048 bits")
    numbers = key.public_key().public_numbers()
    core = {"e": _int_b64(numbers.e), "kty": "RSA", "n": _int_b64(numbers.n)}
    kid = _b64(hashlib.sha256(json.dumps(core, separators=(",", ":"), sort_keys=True).encode()).digest())[:22]
    return {**core, "kid": kid, "use": "sig", "alg": "RS256"}


def generate_rsa_pem() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SigningKeyManager:
    def __init__(
        self,
        keys: Any,
        store: SecretStore,
        clock: Callable[[], datetime] = _utcnow,
        configured_ref: SecretRef | None = None,
        dev_mode: bool = False,
        overlap_seconds: int = KEY_OVERLAP_SECONDS,
    ) -> None:
        self._keys = keys
        self._store = store
        self._clock = clock
        self._configured = configured_ref
        self._dev_mode = dev_mode
        self._overlap = timedelta(seconds=overlap_seconds)
        self._public: dict[str, dict[str, str]] = {}  # kid -> public JWK (immutable for a kid)
        self._checked: set[SecretRef] = set()  # configured references whose key material matched the stored kid
        self._lock = threading.Lock()

    # -- installation and rotation -----------------------------------------------------------------------------
    def _read_pem(self, ref: SecretRef) -> str:
        try:
            return self._store.read(ref, PLATFORM_SECRET_SCOPE).reveal()
        except Exception:
            raise SigningUnavailable("signing key secret could not be resolved") from None

    def _install(self, ref: SecretRef) -> None:
        jwk = public_jwk_from_pem(self._read_pem(ref))
        kid = jwk["kid"]
        now = self._clock()
        existing = self._keys.get_by_kid(kid)
        for key in self._keys.list():
            if key.status == "active" and key.kid != kid:
                self._keys.set_status(key.kid, "retiring", now + self._overlap)
        if existing is None:
            try:
                self._keys.create(kid, ref, now)
            except ConflictError:
                pass  # another replica installed the same key
        elif existing.status != "active":
            self._keys.set_status(kid, "active", None)
        self._public[kid] = jwk

    def rotate(self, new_ref: SecretRef) -> str:
        """Make the key behind ``new_ref`` the active one. The previous key stays valid until the overlap ends."""
        with self._lock:
            self._install(new_ref)
            return public_jwk_from_pem(self._read_pem(new_ref))["kid"]

    def ensure(self) -> None:
        """Install the configured key (or, in development mode only, a generated one) and retire expired keys."""
        with self._lock:
            now = self._clock()
            for key in self._keys.list():
                if key.status == "retiring" and key.retire_after is not None and key.retire_after <= now:
                    self._keys.set_status(key.kid, "retired")
            active = [k for k in self._keys.list() if k.status == "active"]
            if self._configured is not None:
                if not active or active[-1].secret_ref != self._configured:
                    self._install(self._configured)
                    self._checked.add(self._configured)
                elif self._configured not in self._checked:
                    # The secret may have been replaced in place: the stored kid must match the key material.
                    if public_jwk_from_pem(self._read_pem(self._configured))["kid"] != active[-1].kid:
                        self._install(self._configured)
                    self._checked.add(self._configured)
            elif not active:
                if not self._dev_mode:
                    raise SigningUnavailable("no signing key is configured")
                ref = SecretRef(backend="env", name=DEV_SIGNING_KEY_NAME, scope=PLATFORM_SECRET_SCOPE)
                try:
                    self._store.write(ref, generate_rsa_pem())
                except Exception:
                    raise SigningUnavailable("a development signing key could not be created") from None
                self._install(ref)

    # -- use -----------------------------------------------------------------------------------------------------
    def _published(self) -> list[SigningKey]:
        now = self._clock()
        return [
            k
            for k in self._keys.list()
            if k.status == "active" or (k.status == "retiring" and (k.retire_after is None or k.retire_after > now))
        ]

    def jwks(self) -> dict[str, list[dict[str, str]]]:
        """Public keys of the active and still-overlapping keys. No private material."""
        self.ensure()
        keys: list[dict[str, str]] = []
        for key in self._published():
            jwk = self._public.get(key.kid)
            if jwk is None:
                try:
                    jwk = public_jwk_from_pem(self._read_pem(key.secret_ref))
                except SigningUnavailable:
                    continue  # an old key whose secret is gone must not take the other keys down with it
                if jwk["kid"] != key.kid:
                    continue  # the secret now holds different key material: this kid cannot be served
                self._public[key.kid] = jwk
            keys.append(dict(jwk))
        return {"keys": keys}

    def verification_keys(self) -> list[dict[str, str]]:
        return self.jwks()["keys"]

    def sign(self, claims: dict[str, Any]) -> str:
        """Sign with the newest active key. The PEM is resolved here and goes out of scope on return."""
        import jwt

        self.ensure()
        active = [k for k in self._published() if k.status == "active"]
        if not active:
            raise SigningUnavailable("no active signing key")
        key = max(active, key=lambda k: (k.created_at, k.id))
        pem = self._read_pem(key.secret_ref)
        return jwt.encode(claims, pem, algorithm="RS256", headers={"kid": key.kid, "typ": "JWT"})


def new_refresh_token(tenant_id: str, platform: bool = False) -> str:
    """Opaque 256-bit token. The tenant id prefix only selects where to look the hash up; the random part is the
    credential and only its sha256 is stored."""
    return f"{PLATFORM_REFRESH_PREFIX if platform else REFRESH_PREFIX}.{tenant_id}.{secrets.token_urlsafe(32)}"


def split_refresh_token(token: object) -> tuple[bool, str] | None:
    """``(platform, tenant_id)`` from a refresh token, or None when it is not shaped like one."""
    if not isinstance(token, str) or len(token) > 256:
        return None
    prefix, _, rest = token.partition(".")
    tenant_id, _, random_part = rest.partition(".")
    if prefix not in (REFRESH_PREFIX, PLATFORM_REFRESH_PREFIX) or not tenant_id or not random_part:
        return None
    return prefix == PLATFORM_REFRESH_PREFIX, tenant_id


def access_claims(
    *,
    issuer: str,
    audience: str,
    subject: str,
    realm: str,
    session_id: str,
    username: str,
    email: str,
    now: datetime,
    ttl_seconds: int,
    token_use: str = "access",
) -> dict[str, Any]:
    issued = int(now.timestamp())
    return {
        "iss": issuer,
        "aud": audience,
        "sub": subject,
        "iat": issued,
        "exp": issued + ttl_seconds,
        "jti": str(uuid4()),
        "realm": realm,
        "token_use": token_use,
        "sid": session_id,
        "preferred_username": username,
        "email": email,
    }
