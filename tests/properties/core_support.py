"""Shared support for the control-plane, store, provider and policy property tests.

Imported by name from the test files (pytest puts this directory on ``sys.path``). Nothing here is a fixture,
so the sibling property files need no ``conftest.py``.
"""
from __future__ import annotations

import atexit
import base64
import hashlib
import hmac
import inspect
import itertools
import json
import os
import re
import threading
import uuid
from contextlib import contextmanager
from typing import Any, Iterator

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st

from dpe.tenancy import DEFAULT_TENANT_ID, ActorType, Role, TenantContext, TenantStatus
from dpe_store import InMemoryRepository

DATABASE_URL_ENV = "DPE_TEST_DATABASE_URL"

BACKENDS = [
    pytest.param("memory", id="memory"),
    pytest.param("postgres", id="postgres",
                 marks=pytest.mark.skipif(not os.environ.get(DATABASE_URL_ENV),
                                          reason=f"{DATABASE_URL_ENV} is not set")),
]

PROPERTY_SETTINGS = settings(max_examples=100, deadline=None,
                             suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture])

_migrated: set[str] = set()
_repositories: dict[str, Any] = {}
_migrate_lock = threading.Lock()
_counter = itertools.count(1)


@contextmanager
def open_repo(kind: str) -> Iterator[Any]:
    """A fresh InMemoryRepository, or a PostgresRepository on the migrated test database."""
    if kind == "memory":
        yield InMemoryRepository()
        return
    url = os.environ[DATABASE_URL_ENV]
    with _migrate_lock:
        if url not in _migrated:
            from dpe_store.migrate import upgrade
            upgrade(url)
            _migrated.add(url)
    from dpe_store.postgres import PostgresRepository
    with _migrate_lock:
        # One repository (one connection pool) per process: examples use fresh tenants, so they share no rows,
        # and a new engine plus SCRAM login for every example cost more than the example itself.
        if url not in _repositories:
            _repositories[url] = PostgresRepository(url)
            atexit.register(_repositories[url].dispose)
        repository = _repositories[url]
    yield repository


def new_ctx(repo: Any, role: Role = Role.admin, actor_type: ActorType = ActorType.user) -> TenantContext:
    """A context for a brand-new tenant, so Hypothesis examples never share data."""
    n = next(_counter)
    tenant = repo.platform.tenants.create(f"prop-tenant-{os.getpid()}-{n}")
    return TenantContext(tenant_id=tenant.id, user_id=f"prop-user-{n}", role=role,
                         tenant_status=TenantStatus.active, actor_type=actor_type)


# Strategies ------------------------------------------------------------------------------------------------

names = st.text(st.characters(blacklist_categories=("Cs", "Cc")), min_size=1, max_size=40)

_scalars = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(2 ** 31), max_value=2 ** 31 - 1),
    st.floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False),
    st.text(st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"), max_size=20),
)
json_values = st.recursive(
    _scalars,
    lambda children: st.one_of(
        st.lists(children, max_size=3),
        st.dictionaries(st.text(st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
                                min_size=1, max_size=10), children, max_size=3),
    ),
    max_leaves=6,
)
json_objects = st.dictionaries(st.text(st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
                                       min_size=1, max_size=10), json_values, max_size=3)

component_dicts = st.fixed_dictionaries(
    {"type": st.sampled_from(["streaming", "rdbms", "search", "object_storage", "compute", "observability"]),
     "mode": st.sampled_from(["managed", "self_managed"])},
    optional={"settings": json_objects, "public": st.booleans(), "name": names},
)

secret_values = st.from_regex(r"[A-Za-z0-9]{8,24}", fullmatch=True).map(lambda s: f"unit-test-{s}")


# HTTP app harness ------------------------------------------------------------------------------------------
IDP_ISSUER_PREFIX = "https://idp.unit-test.invalid/"
IDP_AUDIENCE = "unit-test-dpe-api"
IDP_KEY = b"unit-test-issuer-key"
IDP_NOW = 1000


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def make_jwt(claims: dict[str, Any], key: bytes = IDP_KEY) -> str:
    """A test-only HS256 token, accepted by ``FakeIdpVerifier``."""
    head = _b64(json.dumps({"alg": "HS256"}).encode())
    body = _b64(json.dumps(claims).encode())
    sig = hmac.new(key, f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(sig)}"


class FakeIdpVerifier:
    """Checks signature, issuer, audience and expiry, like a real verifier. Any failure raises ValueError."""

    def __init__(self, now: int = IDP_NOW) -> None:
        self.now = now

    def verify(self, token: str, issuer: str, audience: str | None) -> dict[str, Any]:
        head, body, sig = token.split(".")
        expected = _b64(hmac.new(IDP_KEY, f"{head}.{body}".encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig.encode(), expected.encode()):
            raise ValueError("bad signature")
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if claims.get("iss") != issuer or claims.get("aud") != audience or claims["exp"] <= self.now:
            raise ValueError("rejected")
        return claims


def idp_claims(issuer: str, subject: str, groups: Any, exp: int = IDP_NOW + 1000, **extra: Any) -> dict[str, Any]:
    return {"iss": issuer, "aud": IDP_AUDIENCE, "sub": subject, "exp": exp, "groups": groups, **extra}


def unique_name(prefix: str = "prop") -> str:
    return f"{prefix}-{os.getpid()}-{uuid.uuid4().hex[:12]}"


class ApiHarness:
    """One /v1 app over ``repo`` with a hashed test token per (tenant, role) and an OIDC authenticator."""

    def __init__(self, repo: Any) -> None:
        from fastapi.testclient import TestClient

        from dpe_api.app import create_app
        from dpe_api.authn import ChainAuthenticator, OidcAuthenticator, TokenAuthenticator
        from dpe_api.dependencies import get_authenticator, get_repository

        self.repo = repo
        self.tokens = TokenAuthenticator(repo)
        self.oidc = OidcAuthenticator(repo, FakeIdpVerifier())
        self.auth = ChainAuthenticator([self.tokens, self.oidc])
        self.app = create_app()
        self.app.dependency_overrides[get_repository] = lambda: repo
        self.app.dependency_overrides[get_authenticator] = lambda: self.auth
        self.client = TestClient(self.app)

    def add_tenant(self, settings: dict[str, Any] | None = None, tenant_id: str | None = None) -> str:
        """Create a tenant (or reuse ``tenant_id`` if it exists) and register one token per role."""
        from dpe_api.authn import hash_token

        existing = self.repo.platform.tenants.get(tenant_id) if tenant_id else None
        if existing is not None:
            tid = existing.id
        elif tenant_id:
            tid = self.repo.platform.tenants.create(unique_name("tenant"), settings, tenant_id=tenant_id).id
        else:
            tid = self.repo.platform.tenants.create(unique_name("tenant"), settings).id
        for role in Role:
            self.tokens.add_hashed_token(hash_token(self.token(tid, role)), tid, self.user(tid, role), role)
        return tid

    def add_default_tenant(self) -> str:
        return self.add_tenant(tenant_id=DEFAULT_TENANT_ID)

    @staticmethod
    def token(tenant_id: str, role: Role) -> str:
        return f"unit-test-token-{tenant_id}-{role.value}"

    @staticmethod
    def user(tenant_id: str, role: Role) -> str:
        return f"unit-test-user-{role.value}-{tenant_id}"

    def headers(self, tenant_id: str, role: Role) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(tenant_id, role)}"}

    def ctx(self, tenant_id: str, role: Role = Role.admin, user_id: str | None = None) -> TenantContext:
        return TenantContext(tenant_id=tenant_id, user_id=user_id or self.user(tenant_id, role), role=role)


def build_app(repo: Any) -> ApiHarness:
    return ApiHarness(repo)


def iter_api_routes(routes: Any, prefix: str = "") -> Iterator[tuple[str, Any]]:
    """Yield (full path, APIRoute), descending into included routers (lazy in recent FastAPI versions)."""
    for route in routes:
        original = getattr(route, "original_router", None)
        if original is not None:
            yield from iter_api_routes(original.routes, prefix + route.include_context.prefix)
        elif hasattr(route, "dependant"):
            yield prefix + route.path, route


def route_permissions(dependant: Any) -> list[Any]:
    """Permissions of every ``require(...)`` guard found anywhere in the dependency tree of a route."""
    found: list[Any] = []
    for dep in dependant.dependencies:
        call = getattr(dep, "call", None)
        if getattr(call, "__name__", "") == "_guard":
            found.append(inspect.getclosurevars(call).nonlocals["permission"])
        found.extend(route_permissions(dep))
    return found


# Routes that authenticate with their own credential instead of ``tenant_ctx``: the password (login), a refresh or
# MFA step token, or a platform token. They never take a tenant from the request. tests/auth/test_public_auth_routes.py
# pins this list, so a new unguarded /v1/auth route cannot hide here.
PUBLIC_AUTH_ROUTES = frozenset({
    ("POST", "/v1/auth/login"), ("POST", "/v1/auth/refresh"), ("POST", "/v1/auth/logout"),
    ("GET", "/v1/auth/discover"), ("GET", "/v1/auth/jwks"),
    ("POST", "/v1/auth/mfa/enroll"), ("POST", "/v1/auth/mfa/verify"),
    ("POST", "/v1/auth/platform/login"), ("GET", "/v1/auth/platform/realms"), ("POST", "/v1/auth/platform/realms"),
    # platform operator routes: guarded by platform_ctx (a platform token), not by a tenant permission
    ("GET", "/v1/auth/platform/users"), ("PUT", "/v1/auth/platform/users/{user_id}"),
    ("POST", "/v1/auth/platform/users/{user_id}/unlock"),
})


def v1_routes(app: Any) -> list[tuple[str, str, Any, list[Any]]]:
    """(method, path template, route, permissions) for every /v1 operation, from ``app.routes``.
    Webhook routes (/v1/hooks/) are left out: they use a per-tenant HMAC signature, not a tenant credential.
    The credential-bearing auth routes in ``PUBLIC_AUTH_ROUTES`` are left out for the same reason."""
    out = []
    for path, route in iter_api_routes(app.routes):
        if not path.startswith("/v1/") or path.startswith("/v1/hooks/"):
            continue
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            if (method, path) in PUBLIC_AUTH_ROUTES:
                continue
            out.append((method, path, route, route_permissions(route.dependant)))
    return out


def fill_path(path: str, ids: dict[str, str], default: str) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: ids.get(m.group(1), default), path)


def send(client: Any, method: str, url: str, headers: dict[str, str] | None = None) -> Any:
    if method == "GET":
        return client.get(url, headers=headers)
    return client.request(method, url, headers=headers, json={})


def detail_of(response: Any) -> Any:
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("detail") if isinstance(body, dict) else None
