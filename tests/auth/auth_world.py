"""A RepoWorld plus the realm services with fakes: a generated signing key, a dict secret backend, a fake fetcher
and a clock that can move forward. Runs on memory and, with DPE_TEST_DATABASE_URL, on PostgreSQL.
Every secret here (keys, passwords, TOTP seeds) is generated inside the test run."""
from __future__ import annotations

import os
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pyotp
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
from repo_world import RepoWorld  # noqa: E402

from dpe.secrets import SecretResolver  # noqa: E402
from dpe.tenancy import DEFAULT_TENANT_ID  # noqa: E402
from dpe_api.auth_realms import passwords  # noqa: E402
from dpe_api.auth_realms.realms import RealmChainAuthenticator  # noqa: E402
from dpe_api.auth_realms.secret_store import SecretStore  # noqa: E402
from dpe_api.auth_realms.services import AccountThrottle, RateLimiter, RealmServices  # noqa: E402
from dpe_api.auth_realms.tokens import SigningKeyManager, generate_rsa_pem  # noqa: E402
from dpe_api.authn import ChainAuthenticator, LegacyEnvAuthenticator  # noqa: E402
from dpe_api.dependencies import get_authenticator, get_realm_services  # noqa: E402
from dpe_store import InMemoryRepository  # noqa: E402
from dpe_store.models import SecretRef  # noqa: E402

ISSUER = "https://dpe.test.invalid"
_PEM_CACHE: list[str] = []


def generated_pem() -> str:
    if not _PEM_CACHE:
        _PEM_CACHE.append(generate_rsa_pem())
    return _PEM_CACHE[0]


class DictBackend:
    """Secret backend and writer in one: a dict keyed by the reference name."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def fetch(self, name: str) -> str:
        return self.values[name]

    def write(self, ref: SecretRef, value: str) -> None:
        self.values[ref.name] = value


class Clock:
    """Real time plus an offset, so that PyJWT (which uses the real clock) and DPE agree until the test moves it."""

    def __init__(self) -> None:
        self.offset = timedelta(0)

    def __call__(self) -> datetime:
        return datetime.now(timezone.utc) + self.offset

    def advance(self, seconds: float) -> None:
        self.offset += timedelta(seconds=seconds)


class FakeFetcher:
    def __init__(self) -> None:
        self.documents: dict[str, Any] = {}
        self.calls: list[str] = []

    def get_json(self, url: str) -> Any:
        self.calls.append(url)
        value = self.documents.get(url)
        if value is None:
            raise RuntimeError("no such document")
        if isinstance(value, Exception):
            raise value
        return value


class AuthWorld(RepoWorld):
    def __init__(self, repo: Any, signing_ref: SecretRef | None = None) -> None:
        super().__init__(repo)
        self.backend = DictBackend()
        self.clock = Clock()
        self.fetcher = FakeFetcher()
        resolver = SecretResolver({"env": self.backend}, dev_mode=True)
        self.store = SecretStore(resolver, {"env": self.backend}, "env")
        ref = signing_ref or SecretRef(backend="env", name="DPE_TEST_SIGNING_KEY", scope="platform")
        self.backend.values[ref.name] = generated_pem()
        self.signing_ref = ref
        signer = SigningKeyManager(repo.platform.signing_keys, self.store, self.clock, ref, dev_mode=True)
        self.services = RealmServices(repo=repo, signer=signer, secrets=self.store, fetcher=self.fetcher,
                                      limiter=RateLimiter(limit=1000), clock=self.clock, issuer=ISSUER,
                                      throttle=AccountThrottle(clock=lambda: self.clock().timestamp()))
        self.chain = RealmChainAuthenticator(repo, self.services)
        self.auth = ChainAuthenticator([self.tokens, LegacyEnvAuthenticator(repo), self.chain])
        app = self.client.app
        app.dependency_overrides[get_authenticator] = lambda: self.auth
        app.dependency_overrides[get_realm_services] = lambda: self.services
        self.slugs: dict[str, str] = {}
        self.passwords: dict[str, str] = {}

    # -- tenants and users ----------------------------------------------------------------------------------------
    def new_tenant(self, name: str, settings: dict[str, Any] | None = None) -> str:
        slug = f"{name}-{uuid4().hex[:10]}"
        domain = f"{slug}.test.invalid"
        tenant_id = self.add_tenant(name, {"slug": slug, "email_domains": [domain], **(settings or {})})
        self.slugs[name] = slug
        from dpe_api.auth_realms.realms import ensure_tenant_realms

        ensure_tenant_realms(self.services, self.repo.platform.tenants.get(tenant_id))
        return tenant_id

    def tctx(self, tenant: str, actor: str = "test-setup"):
        from dpe_api.auth_realms.realms import system_ctx

        return self.repo.for_tenant(system_ctx(self.repo.platform.tenants.get(self.tenant_ids[tenant]), actor))

    def make_user(self, tenant: str, username: str | None = None, role: str | None = "viewer",
                  must_change: bool = False, password: str | None = None) -> tuple[Any, str]:
        username = username or f"user-{uuid4().hex[:8]}"
        password = password or secrets.token_urlsafe(18)
        repo = self.tctx(tenant)
        user = repo.local_users.create(username, f"{username}@{self.slugs.get(tenant, 'x')}.test.invalid",
                                       passwords.hash_password(password), must_change)
        if role:
            from dpe_api.auth_realms.realms import local_realm
            from dpe_api.auth_realms.role_mapping import local_user_rules
            repo.role_mappings.create(f"local:{username}", [role], local_user_rules(local_realm(repo).id, user.id))
        self.passwords[user.id] = password
        return user, password

    # -- HTTP helpers ---------------------------------------------------------------------------------------------
    def login(self, tenant: str, username: str, password: str, **extra: Any):
        return self.client.post("/v1/auth/login", json={"username": username, "password": password,
                                                        "tenant": self.slugs[tenant], **extra})

    def totp(self, secret: str) -> str:
        return pyotp.TOTP(secret).at(self.clock().timestamp())

    def full_login(self, tenant: str, username: str, password: str) -> dict[str, Any]:
        """Sign in, doing the MFA steps when asked. Returns the final body (with the TOTP secret under ``_secret``)."""
        body = self.login(tenant, username, password).json()
        secret = None
        if body.get("step") == "mfa_enrol":
            enrol = self.client.post("/v1/auth/mfa/enroll", json={"mfa_token": body["mfa_token"]}).json()
            secret = enrol["secret"]
            body = self.client.post("/v1/auth/mfa/verify",
                                    json={"mfa_token": body["mfa_token"], "code": self.totp(secret)}).json()
        elif body.get("step") == "mfa_required":
            raise AssertionError("use verify with a known secret")
        body["_secret"] = secret
        return body

    def bearer(self, body: dict[str, Any]) -> dict[str, str]:
        return {"Authorization": f"Bearer {body['access_token']}"}

    def ensure_platform_admin(self) -> tuple[str, str]:
        """The platform operator ``platform-admin`` of the default tenant with a known password and no MFA."""
        realms = self.repo.platform.realms.list_platform()
        if not any(r.type == "native" and r.enabled for r in realms):
            self.repo.platform.realms.create_platform("native", "platform-local", {"operators": ["platform-admin"]})
        password = secrets.token_urlsafe(18)
        from dpe_api.auth_realms.realms import system_ctx

        repo = self.repo.for_tenant(system_ctx(self.repo.platform.tenants.get(DEFAULT_TENANT_ID), "test-setup"))
        user = repo.local_users.get_by_username("platform-admin")
        if user is None:
            user = repo.local_users.create("platform-admin", "", passwords.hash_password(password), False)
        else:
            repo.local_users.update_password(user.id, passwords.hash_password(password), False)
            repo.local_users.set_mfa(user.id, None, False, [])
        return "platform-admin", password


@pytest.fixture(params=["memory", "postgres"])
def aw(request):
    if request.param == "memory":
        yield AuthWorld(InMemoryRepository())
        return
    url = os.environ.get("DPE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("DPE_TEST_DATABASE_URL is not set")
    from dpe_store.migrate import upgrade
    from dpe_store.postgres import PostgresRepository

    upgrade(url)
    repository = PostgresRepository(url)
    yield AuthWorld(repository)
    repository.dispose()


@pytest.fixture
def mem():
    """Memory only, for tests that need to read the whole repository."""
    return AuthWorld(InMemoryRepository())
