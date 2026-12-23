"""Connector catalog, integrations, access requests and access grants. Tenant comes from the credential only."""
from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, status

from dpe.tenancy import TenantContext
from dpe_api.access.connectors import ConnectorProvider, InvalidIntegrationConfig
from dpe_api.access.dependencies import get_access_service, get_connector_provider
from dpe_api.access.schemas import (
    AccessRequestIn, DecisionIn, IntegrationIn, NoticeReadIn, grant_view, notice_view, production_flag_error,
    request_view,
)
from dpe_api.access.service import AccessError, AccessNotFound, AccessService, data_owner_of
from dpe_api.dependencies import get_repository
from dpe_api.guards import Permission, check_body_tenant, check_secret_ref, not_found, require
from dpe_api.routes_deployments import _plaintext_secret_paths
from dpe_store.models_ext import ACCESS_GRANT_STATES, ACCESS_REQUEST_STATES

router = APIRouter(prefix="/v1")


def _run(call: Callable[[], Any]) -> Any:
    """Map service errors to HTTP. A missing id and another tenant's id are the same 404."""
    try:
        return call()
    except AccessNotFound:
        raise not_found() from None
    except AccessError as exc:
        raise HTTPException(status_code=exc.status,
                            detail={"code": exc.code, "message": exc.message, **exc.extra}) from None


def _unprocessable(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": code, "message": message})


def _state_filter(state: str | None, allowed: frozenset[str]) -> str | None:
    if state is not None and state not in allowed:
        raise _unprocessable("invalid_state_filter", f"state must be one of {sorted(allowed)}")
    return state


@router.get("/connectors")
def list_connectors(ctx: TenantContext = Depends(require(Permission.read)), repo=Depends(get_repository),
                    provider: ConnectorProvider = Depends(get_connector_provider)) -> list[dict[str, Any]]:
    tenant_repo = repo.for_tenant(ctx)
    out = []
    for info in provider.catalog():
        entry = info.model_dump(mode="json")
        entry["data_owner"] = data_owner_of(tenant_repo.connector_integrations.get(info.platform_id))
        out.append(entry)
    return out


@router.put("/integrations/connectors/{platform}")
def put_integration(platform: str, payload: IntegrationIn, ctx: TenantContext = Depends(require(Permission.admin)),
                    repo=Depends(get_repository),
                    provider: ConnectorProvider = Depends(get_connector_provider)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    if not provider.known(platform):
        raise not_found()
    if payload.admin_ref.scope != ctx.tenant_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant_mismatch")
    check_secret_ref(ctx, payload.admin_ref)
    config = payload.config
    if _plaintext_secret_paths(config):
        raise _unprocessable("PLAINTEXT_SECRET", "Use the admin_ref instead of a plaintext secret value in config")
    owner = config.get("data_owner")
    if owner is not None and not (isinstance(owner, str) and 0 < len(owner) <= 255):
        raise _unprocessable("invalid_data_owner", "data_owner must be a user id string")
    flag_error = production_flag_error(config)
    if flag_error is not None:
        raise _unprocessable("invalid_production_flag", flag_error)
    try:
        provider.validate_config(platform, config)
    except InvalidIntegrationConfig as exc:
        raise _unprocessable("invalid_integration_config", str(exc)) from None
    repo.for_tenant(ctx).connector_integrations.put(platform, payload.admin_ref, config)
    return {"ok": True, "checks": [{"name": "config", "ok": True,
                                    "message": "Saved. The credential is first used when a grant runs."}]}


@router.post("/access-requests", status_code=status.HTTP_201_CREATED)
def create_access_request(payload: AccessRequestIn, ctx: TenantContext = Depends(require(Permission.write)),
                          service: AccessService = Depends(get_access_service)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    record = _run(lambda: service.submit(ctx, payload.platform_id, payload.access_mode, payload.scope,
                                         payload.justification, payload.duration, payload.principal))
    return request_view(record)


@router.get("/access-requests")
def list_access_requests(state: str | None = Query(default=None),
                         ctx: TenantContext = Depends(require(Permission.read)), repo=Depends(get_repository)
                         ) -> list[dict[str, Any]]:
    wanted = _state_filter(state, ACCESS_REQUEST_STATES)
    return [request_view(r) for r in repo.for_tenant(ctx).access_requests.list(wanted)]


@router.get("/access-requests/{request_id}")
def get_access_request(request_id: str, ctx: TenantContext = Depends(require(Permission.read)),
                       repo=Depends(get_repository)) -> dict[str, Any]:
    record = repo.for_tenant(ctx).access_requests.get(request_id)
    if record is None:
        raise not_found()
    return request_view(record)


def _decide(request_id: str, decision: str, payload: DecisionIn | None, ctx: TenantContext,
            service: AccessService) -> dict[str, Any]:
    """Records the decision only. The worker grants an approved request on its next tick."""
    body = payload or DecisionIn()
    check_body_tenant(ctx, body.tenant_id)
    record = _run(lambda: service.decide(ctx, request_id, decision, body.comment))  # type: ignore[arg-type]
    return request_view(record)


@router.post("/access-requests/{request_id}/approve")
def approve_access_request(request_id: str, payload: DecisionIn | None = None,
                           ctx: TenantContext = Depends(require(Permission.read)),
                           service: AccessService = Depends(get_access_service)) -> dict[str, Any]:
    return _decide(request_id, "approved", payload, ctx, service)


@router.post("/access-requests/{request_id}/reject")
def reject_access_request(request_id: str, payload: DecisionIn | None = None,
                          ctx: TenantContext = Depends(require(Permission.read)),
                          service: AccessService = Depends(get_access_service)) -> dict[str, Any]:
    return _decide(request_id, "rejected", payload, ctx, service)


@router.post("/access-requests/{request_id}/revoke")
def revoke_access_request(request_id: str, ctx: TenantContext = Depends(require(Permission.read)),
                          service: AccessService = Depends(get_access_service)) -> dict[str, Any]:
    """Marks the grant for revocation. The worker removes the permissions and records the end state."""
    return request_view(_run(lambda: service.request_revoke(ctx, request_id)))


@router.get("/access-grants")
def list_access_grants(state: str | None = Query(default=None), ctx: TenantContext = Depends(require(Permission.read)),
                       repo=Depends(get_repository)) -> list[dict[str, Any]]:
    wanted = _state_filter(state, ACCESS_GRANT_STATES)
    return [grant_view(g) for g in repo.for_tenant(ctx).access_grants.list(wanted)]


@router.post("/access-grants/{grant_id}/review")
def review_access_grant(grant_id: str, payload: DecisionIn | None = None,
                        ctx: TenantContext = Depends(require(Permission.approve)),
                        service: AccessService = Depends(get_access_service)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id if payload else None)
    return grant_view(_run(lambda: service.complete_review(ctx, grant_id)))


@router.get("/access-notices")
def list_access_notices(unread_only: bool = Query(default=False),
                        ctx: TenantContext = Depends(require(Permission.read)),
                        repo=Depends(get_repository)) -> list[dict[str, Any]]:
    """The caller's own notices only (for example a rejected access request)."""
    return [notice_view(n) for n in repo.for_tenant(ctx).access_notices.list_for_user(ctx.user_id, unread_only)]


@router.post("/access-notices/{notice_id}/read")
def mark_access_notice_read(notice_id: str, payload: NoticeReadIn | None = None,
                            ctx: TenantContext = Depends(require(Permission.read)),
                            repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id if payload else None)
    tenant_repo = repo.for_tenant(ctx)
    own = next((n for n in tenant_repo.access_notices.list_for_user(ctx.user_id) if n.id == notice_id), None)
    updated = tenant_repo.access_notices.mark_read(notice_id) if own is not None else None
    if updated is None:
        raise not_found()
    return notice_view(updated)
