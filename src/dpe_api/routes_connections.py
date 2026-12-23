"""Tenant-scoped cloud connection and account routes. Only SecretRef is stored, never a secret value."""
from __future__ import annotations

import re
from typing import Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from dpe.secrets import Redactor, SecretBackendUnavailable, SecretResolver, SecretScopeError
from dpe.tenancy import TenantContext
from dpe_api.dependencies import get_connection_verifier, get_repository
from dpe_api.guards import Permission, check_body_tenant, check_secret_ref, not_found, require
from dpe_store.models import Connection, ConnectionStatus, SecretRef, TenantAccount

router = APIRouter(prefix="/v1")


class ConnectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    secret_ref: SecretRef
    metadata: dict[str, str] = Field(default_factory=dict)
    tenant_id: str | None = None


class AccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str = Field(min_length=1)
    external_id: str = Field(min_length=1)
    connection_id: str
    tenant_id: str | None = None


class BindAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: str
    tenant_id: str | None = None


class ConnectionVerifier(Protocol):
    def verify_connection(self, connection: Connection, ctx: TenantContext) -> bool | None:
        """True or False is the result. None means the check is deferred to the worker."""


class DefaultConnectionVerifier:
    """Read-only check: scope and backend availability, plus a dev-mode env resolve. No cloud calls.

    A resolved value lives only in a redactor created for this call. Nothing is registered on state that outlives
    the call or is shared between tenants."""

    def __init__(self, resolver: SecretResolver) -> None:
        self._resolver = resolver

    def verify_connection(self, connection: Connection, ctx: TenantContext) -> bool:
        ref = connection.secret_ref
        try:
            if ref.backend == "env":
                scoped = Redactor()
                scoped.register(self._resolver.resolve(ref, ctx.tenant_id))
            else:
                self._resolver.check(ref, ctx.tenant_id)
        except (SecretScopeError, SecretBackendUnavailable):
            return False
        return True


class DeferredConnectionVerifier:
    """Queue mode: the API process resolves no secret and calls no cloud. The worker verifies pending records."""

    def verify_connection(self, connection: Connection, ctx: TenantContext) -> bool | None:
        return None


_SECRET_WORDS = frozenset({"password", "secret", "token"})
_SECRET_NAMES = frozenset({"api_key", "private_key", "access_key", "client_secret"})
_SEGMENT_SEPARATORS = re.compile(r"[_\-.\s]+")


def denotes_secret(name: object) -> bool:
    """True for a metadata key that names a secret.

    The key is lower-cased and split into segments on ``_``, ``-``, ``.`` and spaces. It names a secret when a
    segment is ``password``, ``secret`` or ``token``, or the whole key is ``api_key``, ``private_key``,
    ``access_key`` or ``client_secret``. Harmless names such as ``key_id`` or ``region_key`` pass.
    """
    key = _SEGMENT_SEPARATORS.sub("_", str(name).strip().lower()).strip("_")
    return key in _SECRET_NAMES or any(segment in _SECRET_WORDS for segment in key.split("_"))


def _dump(record: Any) -> dict[str, Any]:
    return record.model_dump(mode="json")


def _check_scope(ctx: TenantContext, ref: SecretRef) -> None:
    if ref.scope != ctx.tenant_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant_mismatch")
    check_secret_ref(ctx, ref)


@router.post("/connections", status_code=status.HTTP_201_CREATED)
def create_connection(payload: ConnectionCreate, ctx: TenantContext = Depends(require(Permission.admin)),
                      repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    _check_scope(ctx, payload.secret_ref)
    if any(denotes_secret(key) for key in payload.metadata):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"rule_id": "PLAINTEXT_SECRET",
                                    "message": "Connection metadata must not hold secret values; use secret_ref"})
    conn = repo.for_tenant(ctx).connections.create(payload.provider_id, payload.name, payload.secret_ref,
                                                   payload.metadata)
    return _dump(conn)


@router.get("/connections")
def list_connections(ctx: TenantContext = Depends(require(Permission.read)), repo=Depends(get_repository)):
    return [_dump(c) for c in repo.for_tenant(ctx).connections.list()]


@router.get("/connections/{connection_id}")
def get_connection(connection_id: str, ctx: TenantContext = Depends(require(Permission.read)),
                   repo=Depends(get_repository)) -> dict[str, Any]:
    conn = repo.for_tenant(ctx).connections.get(connection_id)
    if conn is None:
        raise not_found()
    return _dump(conn)


@router.post("/connections/{connection_id}/verify")
def verify_connection(connection_id: str, ctx: TenantContext = Depends(require(Permission.admin)),
                      repo=Depends(get_repository), verifier: ConnectionVerifier = Depends(get_connection_verifier),
                      ) -> Any:
    tenant_repo = repo.for_tenant(ctx)
    conn = tenant_repo.connections.get(connection_id)
    if conn is None:
        raise not_found()
    ok = verifier.verify_connection(conn, ctx)
    if ok is None:
        updated = tenant_repo.connections.set_status(connection_id, ConnectionStatus.pending)
        if updated is None:
            raise not_found()
        tenant_repo.audit.append("connection.verify_requested", "connection", connection_id)
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=_dump(updated))
    updated = tenant_repo.connections.set_status(connection_id, ConnectionStatus.active if ok
                                                 else ConnectionStatus.failed)
    if updated is None:
        raise not_found()
    return _dump(updated)


@router.post("/accounts", status_code=status.HTTP_201_CREATED)
def create_account(payload: AccountCreate, ctx: TenantContext = Depends(require(Permission.admin)),
                   repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    tenant_repo = repo.for_tenant(ctx)
    conn = tenant_repo.connections.get(payload.connection_id)
    if conn is None or conn.provider_id != payload.provider_id:
        raise not_found()
    if conn.status != ConnectionStatus.active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="connection_not_active")
    account = tenant_repo.accounts.create(payload.provider_id, payload.external_id, payload.connection_id)
    if account is None:
        raise not_found()
    return _dump(account)


@router.get("/accounts")
def list_accounts(ctx: TenantContext = Depends(require(Permission.read)), repo=Depends(get_repository)):
    return [_dump(a) for a in repo.for_tenant(ctx).accounts.list()]


@router.post("/accounts/{account_id}/verify")
def verify_account(account_id: str, ctx: TenantContext = Depends(require(Permission.admin)),
                   repo=Depends(get_repository), verifier: ConnectionVerifier = Depends(get_connection_verifier),
                   ) -> Any:
    tenant_repo = repo.for_tenant(ctx)
    account: TenantAccount | None = tenant_repo.accounts.get(account_id)
    if account is None:
        raise not_found()
    conn = tenant_repo.connections.get(account.connection_id)
    ok = conn is not None and verifier.verify_connection(conn, ctx)
    if conn is not None and ok is None:
        updated = tenant_repo.accounts.set_status(account_id, ConnectionStatus.pending)
        if updated is None:
            raise not_found()
        tenant_repo.audit.append("account.verify_requested", "tenant_account", account_id)
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=_dump(updated))
    updated = tenant_repo.accounts.set_status(account_id, ConnectionStatus.active if ok else ConnectionStatus.failed)
    if updated is None:
        raise not_found()
    return _dump(updated)


@router.put("/environments/{environment_id}/account")
def bind_environment_account(environment_id: str, payload: BindAccount,
                             ctx: TenantContext = Depends(require(Permission.admin)),
                             repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    env = repo.for_tenant(ctx).environments.bind_account(environment_id, payload.account_id)
    if env is None:
        raise not_found()
    return _dump(env)


__all__ = ["ConnectionVerifier", "DefaultConnectionVerifier", "DeferredConnectionVerifier", "router"]
