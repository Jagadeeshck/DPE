from __future__ import annotations

import weakref

from typing import Any

from fastapi import Depends

from dpe import runner as dpe_runner
from dpe.db_settings import database_configured, resolve_database_url
from dpe.secrets import (
    AWS_TENANT_PREFIX, PLATFORM_FILE_BACKEND, PlatformFileSecretBackend, Redactor, SecretResolver, parse_dev_mode,
)
from dpe.tenancy import DEFAULT_TENANT_ID
from dpe_api.authn import (
    Authenticator,
    ChainAuthenticator,
    JwksCache,
    LegacyEnvAuthenticator,
    OidcAuthenticator,
    PyJwtVerifier,
    TokenAuthenticator,
)
from dpe_api.store import FileStore
from dpe_api.tenant_state import TenantState
from dpe_state import ModePolicy, tenant_is_poc
from dpe_store import InMemoryRepository

store = FileStore()
_repository: Any = None
_job_queue: Any = None
_authenticator: Authenticator | None = None


def get_store() -> FileStore:
    return store


def get_runner():
    return dpe_runner.deploy


def get_repository() -> Any:
    """Process-wide repository for /v1 routes. The default tenant exists from the start.
    With ``DPE_DATABASE_URL`` set (queue mode) it is the PostgreSQL repository shared with the worker."""
    global _repository
    if _repository is None:
        url = resolve_database_url()
        if url:
            from dpe_store.postgres import PostgresRepository
            repo: Any = PostgresRepository(url)
            if repo.platform.tenants.get(DEFAULT_TENANT_ID) is None:
                repo.platform.tenants.create("default", tenant_id=DEFAULT_TENANT_ID)
        else:
            repo = InMemoryRepository()
            repo.platform.tenants.create("default", tenant_id=DEFAULT_TENANT_ID)
        _repository = repo
    return _repository


def _jwks_fetch(issuer: str):
    raise RuntimeError("No JWKS fetcher is configured")


def get_authenticator() -> Authenticator:
    global _authenticator
    if _authenticator is None:
        repo = get_repository()
        verifier = PyJwtVerifier(JwksCache(_jwks_fetch))
        _authenticator = ChainAuthenticator([
            TokenAuthenticator(repo),
            LegacyEnvAuthenticator(repo),
            OidcAuthenticator(repo, verifier),
        ])
    return _authenticator


_tenant_states: "weakref.WeakKeyDictionary[Any, TenantState]" = weakref.WeakKeyDictionary()


def get_tenant_state(repo: Any = Depends(get_repository)) -> TenantState:
    """One TenantState per repository, until WS2 provides repository tables for it."""
    if repo not in _tenant_states:
        _tenant_states[repo] = TenantState()
    return _tenant_states[repo]


redactor = Redactor()  # never holds registered values: those belong on a redactor scoped to one tenant and job
_secret_resolver: SecretResolver | None = None


def get_redactor() -> Redactor:
    return redactor


def get_secret_resolver() -> SecretResolver:
    """Cloud backends are injected by deployment; none are configured here. Env backend is dev mode only. The
    ``platform-file`` backend reads DPE's own per-tenant secrets (the Kibana signal token) from
    DPE_PLATFORM_SECRETS_DIR."""
    global _secret_resolver
    if _secret_resolver is None:
        _secret_resolver = SecretResolver({PLATFORM_FILE_BACKEND: PlatformFileSecretBackend.from_env()},
                                          dev_mode=parse_dev_mode(),
                                          name_prefixes={PLATFORM_FILE_BACKEND: AWS_TENANT_PREFIX})
    return _secret_resolver


def get_job_queue():
    """The job queue when the control plane runs in queue mode (``DPE_DATABASE_URL`` set), else None."""
    global _job_queue
    if not database_configured():
        return None
    if _job_queue is None:
        from dpe_worker import PostgresJobQueue
        _job_queue = PostgresJobQueue(get_repository())
    return _job_queue


def get_mode_policy(repo: Any = Depends(get_repository)) -> ModePolicy:
    """``platform_managed`` state is allowed in development mode and for proof-of-concept tenants only."""
    def poc_lookup(tenant_id: str) -> bool:
        tenant = repo.platform.tenants.get(tenant_id)
        return tenant is not None and tenant_is_poc(tenant)

    return ModePolicy(dev_mode=parse_dev_mode(), poc_lookup=poc_lookup)


def get_state_backend_verifier():
    """Cloud clients never live in the API process: verification is always deferred to the worker.

    Tests and local development inject ``InProcessStateBackendVerifier`` through ``dependency_overrides``."""
    from dpe_api.routes_state_backends import DeferredStateBackendVerifier

    return DeferredStateBackendVerifier()


def get_connection_verifier(queue: Any = Depends(get_job_queue)):
    from dpe_api.routes_connections import DefaultConnectionVerifier, DeferredConnectionVerifier

    if queue is not None:
        return DeferredConnectionVerifier()
    return DefaultConnectionVerifier(get_secret_resolver())
