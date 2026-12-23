from __future__ import annotations

import os
import weakref

from typing import Any

from fastapi import Depends

from dpe import runner as dpe_runner
from dpe.secrets import Redactor, SecretResolver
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
from dpe_store import InMemoryRepository

store = FileStore()
_repository: InMemoryRepository | None = None
_authenticator: Authenticator | None = None


def get_store() -> FileStore:
    return store


def get_runner():
    return dpe_runner.deploy


def get_repository() -> InMemoryRepository:
    """Process-wide repository for /v1 routes. The default tenant exists from the start."""
    global _repository
    if _repository is None:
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


def get_tenant_state(repo: InMemoryRepository = Depends(get_repository)) -> TenantState:
    """One TenantState per repository, until WS2 provides repository tables for it."""
    if repo not in _tenant_states:
        _tenant_states[repo] = TenantState()
    return _tenant_states[repo]


redactor = Redactor()  # never holds registered values: those belong on a redactor scoped to one tenant and job
_secret_resolver: SecretResolver | None = None


def get_redactor() -> Redactor:
    return redactor


def get_secret_resolver() -> SecretResolver:
    """Cloud backends are injected by deployment; none are configured here. Env backend is dev mode only."""
    global _secret_resolver
    if _secret_resolver is None:
        _secret_resolver = SecretResolver({}, dev_mode=os.getenv("DPE_DEV_MODE", "false").lower() == "true")
    return _secret_resolver


def get_connection_verifier():
    from dpe_api.routes_connections import DefaultConnectionVerifier

    return DefaultConnectionVerifier(get_secret_resolver())
