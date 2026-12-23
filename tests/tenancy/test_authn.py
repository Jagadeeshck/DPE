from __future__ import annotations

import base64
import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from dpe.tenancy import DEFAULT_TENANT_ID, Role, TenantStatus
from dpe_api.app import create_app
from dpe_api.authn import (
    AuthenticationError,
    ChainAuthenticator,
    JwksCache,
    LegacyEnvAuthenticator,
    OidcAuthenticator,
    TokenAuthenticator,
    hash_token,
)
from dpe_api.dependencies import get_authenticator, get_repository
from dpe_store import InMemoryRepository

ISSUER = "https://idp.example.test"
TEST_KEY = b"test-issuer-key"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def make_jwt(claims: dict) -> str:
    head = _b64(json.dumps({"alg": "HS256"}).encode())
    body = _b64(json.dumps(claims).encode())
    sig = hmac.new(TEST_KEY, f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(sig)}"


class Hs256Verifier:
    def __init__(self, now: int = 1000) -> None:
        self.now = now

    def verify(self, token: str, issuer: str, audience):
        head, body, sig = token.split(".")
        expected = _b64(hmac.new(TEST_KEY, f"{head}.{body}".encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            raise ValueError("bad signature")
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if claims["iss"] != issuer or claims["exp"] <= self.now:
            raise ValueError("rejected")
        return claims


@pytest.fixture
def repo():
    r = InMemoryRepository()
    r.platform.tenants.create("default", tenant_id=DEFAULT_TENANT_ID)
    return r


@pytest.fixture
def oidc_tenant(repo):
    return repo.platform.tenants.create("acme", {
        "oidc_issuer": ISSUER,
        "oidc_audience": "dpe-api",
        "idp_group_roles": {"dpe-viewers": "viewer", "dpe-builders": "builder", "dpe-admins": "admin"},
    })


def _oidc(repo):
    return OidcAuthenticator(repo, Hs256Verifier())


def _bearer(groups, exp=2000, iss=ISSUER):
    return "Bearer " + make_jwt({"iss": iss, "sub": "u1", "exp": exp, "groups": groups})


def test_oidc_highest_mapped_role_wins(repo, oidc_tenant):
    ctx = _oidc(repo).authenticate(_bearer(["dpe-viewers", "dpe-admins", "unmapped"]))
    assert ctx.role == Role.admin and ctx.tenant_id == oidc_tenant.id and ctx.user_id == "u1"
    assert _oidc(repo).authenticate(_bearer(["dpe-viewers", "dpe-builders"])).role == Role.builder


@pytest.mark.parametrize("token", [
    _bearer(["nobody"]),
    _bearer(["dpe-admins"], exp=500),
    _bearer(["dpe-admins"], iss="https://other.example.test"),
    "Bearer not-a-jwt",
    "Bearer a.b.c",
])
def test_oidc_rejects(repo, oidc_tenant, token):
    with pytest.raises(AuthenticationError):
        _oidc(repo).authenticate(token)


def test_oidc_tampered_signature_rejected(repo, oidc_tenant):
    token = _bearer(["dpe-admins"])[:-3] + "AAA"
    with pytest.raises(AuthenticationError):
        _oidc(repo).authenticate(token)


def test_token_authenticator_hashes_and_reads_live_status(repo):
    tokens = TokenAuthenticator(repo)
    tokens.add_hashed_token(hash_token("tok-1"), DEFAULT_TENANT_ID, "u", Role.builder)
    assert all("tok-1" not in str(e) for e in tokens._entries)
    assert tokens.authenticate("Bearer tok-1").tenant_status == TenantStatus.active
    repo.platform.tenants.set_status(DEFAULT_TENANT_ID, TenantStatus.suspended)
    assert tokens.authenticate("Bearer tok-1").tenant_status == TenantStatus.suspended


def test_unknown_tenant_is_rejected(repo):
    tokens = TokenAuthenticator(repo)
    tokens.add_hashed_token(hash_token("tok"), "no-such-tenant", "u", Role.admin)
    with pytest.raises(AuthenticationError):
        tokens.authenticate("Bearer tok")


def test_legacy_env_maps_to_default_tenant(repo, monkeypatch):
    monkeypatch.setenv("DPE_API_TOKEN", "legacy-test-token")
    monkeypatch.setenv("DPE_API_USERS", json.dumps({"v-tok": {"username": "vee", "role": "viewer"}}))
    auth = LegacyEnvAuthenticator(repo)
    assert auth.authenticate("Bearer legacy-test-token").role == Role.admin
    ctx = auth.authenticate("Bearer v-tok")
    assert (ctx.tenant_id, ctx.user_id, ctx.role) == (DEFAULT_TENANT_ID, "vee", Role.viewer)
    with pytest.raises(AuthenticationError):
        auth.authenticate(None)
    monkeypatch.setenv("DPE_API_ALLOW_UNAUTHENTICATED_DEV", "true")
    assert auth.authenticate(None).user_id == "dev-user"


def test_jwks_cache_ttl():
    clock = [0.0]
    calls = []
    cache = JwksCache(lambda issuer: calls.append(issuer) or [{"kid": "k"}], ttl=10, clock=lambda: clock[0])
    cache.get("i")
    cache.get("i")
    assert len(calls) == 1
    clock[0] = 11
    cache.get("i")
    assert len(calls) == 2


def test_all_failures_return_identical_401(repo, oidc_tenant, monkeypatch):
    monkeypatch.setenv("DPE_API_TOKEN", "legacy-test-token")
    auth = ChainAuthenticator([TokenAuthenticator(repo), LegacyEnvAuthenticator(repo), _oidc(repo)])
    app = create_app()
    app.dependency_overrides[get_repository] = lambda: repo
    app.dependency_overrides[get_authenticator] = lambda: auth
    client = TestClient(app)
    cases = [None, "Basic abc", "Bearer", "Bearer unknown", _bearer(["dpe-admins"], exp=1), "Bearer a.b.c"]
    responses = [client.get("/v1/me", headers={"Authorization": c} if c else {}) for c in cases]
    assert {r.status_code for r in responses} == {401}
    assert len({r.text for r in responses}) == 1
    assert client.get("/v1/me", headers={"Authorization": _bearer(["dpe-admins"])}).status_code == 200


def test_oidc_tenant_without_audience_is_refused(repo):
    repo.platform.tenants.create("noaud", {"oidc_issuer": ISSUER, "idp_group_roles": {"g": "admin"}})
    with pytest.raises(AuthenticationError):
        _oidc(repo).authenticate(_bearer(["g"]))


def _rsa_verifier(monkeypatch):
    jwt = pytest.importorskip("jwt")
    from cryptography.hazmat.primitives.asymmetric import rsa
    from dpe_api.authn import PyJwtVerifier

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk["kid"] = "k1"

    class Jwks:
        def get(self, issuer):
            return [jwk]

    return jwt, key, PyJwtVerifier(Jwks())


@pytest.mark.parametrize("claims,audience", [
    ({"iss": ISSUER, "sub": "u", "iat": 1, "aud": "dpe-api"}, "dpe-api"),
    ({"iss": ISSUER, "sub": "u", "iat": 1, "exp": 4102444800, "aud": "other-app"}, "dpe-api"),
    ({"iss": ISSUER, "sub": "u", "iat": 1, "exp": 4102444800, "aud": "dpe-api"}, None),
])
def test_pyjwt_verifier_rejects_missing_exp_wrong_or_unset_audience(monkeypatch, claims, audience):
    jwt, key, verifier = _rsa_verifier(monkeypatch)
    token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})
    with pytest.raises(Exception):
        verifier.verify(token, ISSUER, audience)
    good = dict(claims, exp=4102444800, aud="dpe-api")
    good_token = jwt.encode(good, key, algorithm="RS256", headers={"kid": "k1"})
    if audience:
        assert verifier.verify(good_token, ISSUER, audience)["sub"] == "u"
@pytest.mark.parametrize("extra", [{"nonce": "n-1"}, {"token_use": "id"}, {"typ": "ID_Token"}, {"token_use": "id_token"}])
def test_oidc_rejects_id_token_as_bearer(repo, oidc_tenant, extra):
    token = "Bearer " + make_jwt({"iss": ISSUER, "sub": "u1", "exp": 2000, "groups": ["dpe-admins"], **extra})
    with pytest.raises(AuthenticationError):
        _oidc(repo).authenticate(token)


def test_oidc_accepts_access_token_markers(repo, oidc_tenant):
    token = "Bearer " + make_jwt({"iss": ISSUER, "sub": "u1", "exp": 2000, "groups": ["dpe-admins"],
                                  "token_use": "access", "typ": "at+jwt"})
    assert _oidc(repo).authenticate(token).role == Role.admin


def test_oidc_audience_passed_to_verifier_is_tenant_oidc_audience(repo, oidc_tenant):
    seen = []

    class Spy(Hs256Verifier):
        def verify(self, token, issuer, audience):
            seen.append(audience)
            return super().verify(token, issuer, audience)

    OidcAuthenticator(repo, Spy()).authenticate(_bearer(["dpe-admins"]))
    assert seen == ["dpe-api"]
