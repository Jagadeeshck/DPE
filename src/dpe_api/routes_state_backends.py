"""Tenant-scoped state backend routes. The config holds bucket, table and workspace names, never a secret.

Verification calls the cloud, so in queue mode the API only marks the record ``pending`` and the worker's
``VerificationTasks`` verifies it (see ``dpe_worker.verification``)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Protocol

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import TenantContext
from dpe_api.dependencies import get_mode_policy, get_redactor, get_repository, get_state_backend_verifier
from dpe_api.guards import Permission, check_body_tenant, not_found, require
from dpe_state import (
    BackendCheck, ModePolicy, StateBackend, StrategyNotAllowedError, status_from_check,
    validate_backend_config,
)
from dpe_store.models import (
    RunStatus, StateBackendRecord, StateBackendStatus, StateBackendStrategy, TenantAccount,
)

router = APIRouter(prefix="/v1")


class StateBackendPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy: StateBackendStrategy
    account_id: str
    config: dict[str, Any] = {}
    tenant_id: str | None = None


class StateBackendVerifier(Protocol):
    def verify(self, record: StateBackendRecord, account: TenantAccount, ctx: TenantContext) -> BackendCheck | None:
        """A ``BackendCheck`` is the result. None means the check is deferred to the worker."""


class DeferredStateBackendVerifier:
    """The API process builds no cloud client and resolves no secret. The worker verifies pending records."""

    def verify(self, record: StateBackendRecord, account: TenantAccount, ctx: TenantContext) -> BackendCheck | None:
        return None


class InProcessStateBackendVerifier:
    """Verifies in the calling process. For tests and local development, never with cloud clients in the API
    process."""

    def __init__(self, backend_factory: Callable[[StateBackendRecord, TenantAccount], StateBackend],
                 resolver: SecretResolver, policy: ModePolicy) -> None:
        self._factory = backend_factory
        self._resolver = resolver
        self._policy = policy

    def verify(self, record: StateBackendRecord, account: TenantAccount, ctx: TenantContext) -> BackendCheck | None:
        self._policy.require(record.strategy, record.tenant_id)
        return self._factory(record, account).verify(account, self._resolver)


def _dump(record: Any) -> dict[str, Any]:
    return record.model_dump(mode="json")


@router.put("/environments/{environment_id}/state-backend")
def put_state_backend(environment_id: str, payload: StateBackendPut,
                      ctx: TenantContext = Depends(require(Permission.admin)), repo=Depends(get_repository),
                      policy: ModePolicy = Depends(get_mode_policy)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    tenant_repo = repo.for_tenant(ctx)
    environment = tenant_repo.environments.get(environment_id)
    if environment is None:
        raise not_found()
    if payload.account_id != environment.account_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
            "code": "account_mismatch", "message": "account_id is not the account bound to the environment"})
    config = validate_backend_config(payload.strategy, payload.config)  # InvalidBackendConfigError is a ValueError: 422
    try:
        policy.require(payload.strategy, ctx.tenant_id)
    except StrategyNotAllowedError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={
            "code": "strategy_not_allowed", "message": str(exc)}) from None
    existing = tenant_repo.state_backends.get_for_environment(environment_id)
    if existing is not None and existing.strategy == payload.strategy and existing.config == config:
        return _dump(existing)
    record = tenant_repo.state_backends.create(environment_id, payload.strategy, config)
    if record is None:
        raise not_found()
    return _dump(record)


@router.post("/environments/{environment_id}/state-backend/replace")
def replace_state_backend(environment_id: str, payload: StateBackendPut,
                          ctx: TenantContext = Depends(require(Permission.admin)), repo=Depends(get_repository),
                          policy: ModePolicy = Depends(get_mode_policy)) -> dict[str, Any]:
    """Replace the environment's state backend. Admin only, audited (``state_backend.replaced``), refused while a run
    of the environment is queued or running. The record keeps its id and goes back to ``pending``: plan and apply
    return ``409 state_backend_not_active`` until ``POST /v1/state-backends/{id}/verify`` makes it ``active``.
    Terraform state is not moved."""
    check_body_tenant(ctx, payload.tenant_id)
    tenant_repo = repo.for_tenant(ctx)
    environment = tenant_repo.environments.get(environment_id)
    if environment is None:
        raise not_found()
    if payload.account_id != environment.account_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
            "code": "account_mismatch", "message": "account_id is not the account bound to the environment"})
    config = validate_backend_config(payload.strategy, payload.config)
    try:
        policy.require(payload.strategy, ctx.tenant_id)
    except StrategyNotAllowedError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={
            "code": "strategy_not_allowed", "message": str(exc)}) from None
    existing = tenant_repo.state_backends.get_for_environment(environment_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
            "code": "state_backend_not_set", "message": "the environment has no state backend; use PUT"})
    if existing.strategy == payload.strategy and existing.config == config:
        return _dump(existing)
    if any(tenant_repo.runs.list(environment_id, run_status) for run_status in (RunStatus.queued, RunStatus.running)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
            "code": "runs_in_progress", "message": "runs of this environment are queued or running"})
    record = tenant_repo.state_backends.replace(environment_id, payload.strategy, config)
    if record is None:
        raise not_found()
    return _dump(record)


@router.get("/environments/{environment_id}/state-backend")
def get_state_backend(environment_id: str, ctx: TenantContext = Depends(require(Permission.write)),
                      repo=Depends(get_repository)) -> dict[str, Any]:
    record = repo.for_tenant(ctx).state_backends.get_for_environment(environment_id)
    if record is None:
        raise not_found()
    return _dump(record)


@router.post("/state-backends/{backend_id}/verify")
def verify_state_backend(backend_id: str, ctx: TenantContext = Depends(require(Permission.admin)),
                         repo=Depends(get_repository),
                         verifier: StateBackendVerifier = Depends(get_state_backend_verifier),
                         redactor: Redactor = Depends(get_redactor)) -> Any:
    tenant_repo = repo.for_tenant(ctx)
    record = tenant_repo.state_backends.get(backend_id)
    if record is None:
        raise not_found()
    account = tenant_repo.accounts.get(record.account_id)
    if account is None:
        raise not_found()
    try:
        check = verifier.verify(record, account, ctx)
    except StrategyNotAllowedError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={
            "code": "strategy_not_allowed", "message": str(exc)}) from None
    if check is None:
        updated = tenant_repo.state_backends.set_status(record.id, StateBackendStatus.pending)
        if updated is None:
            raise not_found()
        tenant_repo.audit.append("state_backend.verify_requested", "state_backend", record.id)
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=_dump(updated))
    updated = tenant_repo.state_backends.set_status(record.id, status_from_check(check), datetime.now(timezone.utc))
    if updated is None:
        raise not_found()

    def part(result: Any) -> dict[str, Any]:
        return {"ok": result.ok, "message": redactor.scrub_text(result.message)}

    return {"id": updated.id, "status": updated.status.value, "access": part(check.access),
            "lock": part(check.lock), "encryption": part(check.encryption)}


__all__ = ["DeferredStateBackendVerifier", "InProcessStateBackendVerifier", "StateBackendVerifier", "router"]
