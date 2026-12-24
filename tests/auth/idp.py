"""A fake customer identity provider for the realm tests: a generated RSA key, its JWKS and signed tokens."""
from __future__ import annotations

import time
from typing import Any
from uuid import uuid4

import jwt

from dpe_api.auth_realms.tokens import generate_rsa_pem, public_jwk_from_pem


class Idp:
    def __init__(self, issuer: str | None = None) -> None:
        self.issuer = issuer or f"https://idp-{uuid4().hex[:8]}.test.invalid"
        self.pem = generate_rsa_pem()
        self.jwk = public_jwk_from_pem(self.pem)

    @property
    def jwks(self) -> dict[str, Any]:
        return {"keys": [self.jwk]}

    def publish(self, fetcher: Any) -> None:
        fetcher.documents[self.issuer + "/.well-known/openid-configuration"] = {
            "issuer": self.issuer, "jwks_uri": self.issuer + "/keys"}
        fetcher.documents[self.issuer + "/keys"] = self.jwks

    def token(self, audience: Any, subject: str = "user-1", lifetime: int = 600, key_pem: str | None = None,
              **claims: Any) -> str:
        now = int(time.time())
        payload = {"iss": self.issuer, "aud": audience, "sub": subject, "iat": now, "exp": now + lifetime, **claims}
        return jwt.encode(payload, key_pem or self.pem, algorithm="RS256", headers={"kid": self.jwk["kid"]})


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
