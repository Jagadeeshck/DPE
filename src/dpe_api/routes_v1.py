"""Tenant-scoped /v1 routes (docs/contracts/rest-api-v1.yaml). Tenant identity comes only from ``tenant_ctx``."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from dpe.tenancy import DEFAULT_TENANT_ID, TenantContext, TenantStatus
from dpe_api.dependencies import get_repository
from dpe_api.guards import (
    PERMISSIONS,
    Permission,
    check_body_tenant,
    not_found,
    permissions_for,
    require,
    tenant_ctx,
)
from dpe_store.models import EnvironmentType
from dpe_store.models_ext import validate_mfa_policy

router = APIRouter(prefix="/v1")


class TenantCreate(BaseModel):
    name: str = Field(min_length=1)
    settings: dict[str, Any] = Field(default_factory=dict)


class NamedInput(BaseModel):
    name: str = Field(min_length=1)
    description: str = ""
    parent_id: str | None = None
    labels: dict[str, str] | None = None
    tenant_id: str | None = None


class EnvironmentCreate(BaseModel):
    name: str = Field(min_length=1)
    project_id: str
    region: str | None = None
    account_id: str | None = None
    production: bool = False
    tenant_id: str | None = None


def _dump(record: Any, **extra: Any) -> dict[str, Any]:
    return {**record.model_dump(mode="json"), **extra}


def _tenant_body(tenant: Any) -> dict[str, Any]:
    return _dump(tenant)


def _require_platform_operator(ctx: TenantContext = Depends(require(Permission.admin))) -> TenantContext:
    if ctx.tenant_id != DEFAULT_TENANT_ID:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="insufficient_role")
    return ctx


@router.get("/me")
def get_me(ctx: TenantContext = Depends(tenant_ctx), repo=Depends(get_repository)) -> dict[str, Any]:
    return {
        "tenant_id": ctx.tenant_id,
        "user_id": ctx.user_id,
        "role": ctx.role.value,
        "tenant_status": ctx.tenant_status.value,
        "permissions": permissions_for(ctx.role),
        "memberships": _memberships(ctx, repo),
    }


def _membership_body(tenant: Any, role: Any) -> dict[str, Any]:
    settings = tenant.settings or {}
    return {
        "tenant_id": tenant.id,
        "name": tenant.name,
        "role": role.value,
        "tenant_status": tenant.status.value,
        "oidc_issuer": settings.get("oidc_issuer") or None,
        "oidc_client_id": settings.get("oidc_client_id") or None,
    }


def _memberships(ctx: TenantContext, repo: Any) -> list[dict[str, Any]]:
    """Tenants of the credential's user, from the platform repository only. The active tenant is always first."""
    users = repo.platform.users
    user = users.get(ctx.user_id) or users.get_by_subject(ctx.user_id)
    result: list[dict[str, Any]] = []
    seen = {ctx.tenant_id}
    for membership in users.memberships(user.id) if user is not None else []:
        tenant = repo.platform.tenants.get(membership.tenant_id)
        if tenant is None or tenant.id in seen:
            continue
        seen.add(tenant.id)
        result.append(_membership_body(tenant, membership.role))
    active = repo.platform.tenants.get(ctx.tenant_id)
    if active is not None:
        result.insert(0, _membership_body(active, ctx.role))
    return result


@router.post("/tenants", status_code=status.HTTP_201_CREATED)
def create_tenant(payload: TenantCreate, _: TenantContext = Depends(_require_platform_operator),
                  repo=Depends(get_repository)) -> dict[str, Any]:
    settings = payload.settings or {}
    if "mfa_policy" in settings:
        try:
            settings = {**settings, "mfa_policy": validate_mfa_policy(settings["mfa_policy"])}
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                                detail={"code": "invalid_request", "message": str(exc)}) from None
    issuer, audience = settings.get("oidc_issuer"), settings.get("oidc_audience")
    if isinstance(issuer, str) and issuer and isinstance(audience, str) and audience:
        # an (issuer, audience) pair routes tokens to one tenant only: refuse a pair already bound anywhere
        taken = repo.platform.realms.find_by_binding(issuer, audience) is not None or any(
            (t.settings or {}).get("oidc_issuer") == issuer and (t.settings or {}).get("oidc_audience") == audience
            for t in repo.platform.tenants.list())
        if taken:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail={"code": "conflict", "message": "The name or binding is already in use"})
    return _tenant_body(repo.platform.tenants.create(payload.name, settings))


@router.post("/tenants/{tenant_id}/suspend")
def suspend_tenant(tenant_id: str, _: TenantContext = Depends(_require_platform_operator),
                   repo=Depends(get_repository)) -> dict[str, Any]:
    if tenant_id == DEFAULT_TENANT_ID:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="default_tenant_cannot_be_suspended")
    tenant = repo.platform.tenants.set_status(tenant_id, TenantStatus.suspended)
    if tenant is None:
        raise not_found()
    return _tenant_body(tenant)


# Workspaces ------------------------------------------------------------------------------------------------
@router.get("/workspaces")
def list_workspaces(ctx: TenantContext = Depends(require(Permission.read)), repo=Depends(get_repository)):
    return [_dump(w) for w in repo.for_tenant(ctx).workspaces.list()]


@router.post("/workspaces", status_code=status.HTTP_201_CREATED)
def create_workspace(payload: NamedInput, ctx: TenantContext = Depends(require(Permission.write)),
                     repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    return _dump(repo.for_tenant(ctx).workspaces.create(payload.name, payload.description, owner=ctx.user_id))


@router.get("/workspaces/{workspace_id}")
def get_workspace(workspace_id: str, ctx: TenantContext = Depends(require(Permission.read)),
                  repo=Depends(get_repository)) -> dict[str, Any]:
    workspace = repo.for_tenant(ctx).workspaces.get(workspace_id)
    if workspace is None:
        raise not_found()
    return _dump(workspace)


@router.put("/workspaces/{workspace_id}")
def update_workspace(workspace_id: str, payload: NamedInput, ctx: TenantContext = Depends(require(Permission.write)),
                     repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    changes: dict[str, Any] = {"name": payload.name}
    if "description" in payload.model_fields_set:
        changes["description"] = payload.description
    workspace = repo.for_tenant(ctx).workspaces.update(workspace_id, **changes)
    if workspace is None:
        raise not_found()
    return _dump(workspace)


@router.delete("/workspaces/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workspace(workspace_id: str, ctx: TenantContext = Depends(require(Permission.write)),
                     repo=Depends(get_repository)) -> Response:
    if not repo.for_tenant(ctx).workspaces.delete(workspace_id):
        raise not_found()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Projects --------------------------------------------------------------------------------------------------
@router.get("/projects")
def list_projects(workspace_id: str | None = None, ctx: TenantContext = Depends(require(Permission.read)),
                  repo=Depends(get_repository)):
    return [_dump(p, parent_id=p.workspace_id) for p in repo.for_tenant(ctx).projects.list(workspace_id)]


@router.post("/projects", status_code=status.HTTP_201_CREATED)
def create_project(payload: NamedInput, ctx: TenantContext = Depends(require(Permission.write)),
                   repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    project = repo.for_tenant(ctx).projects.create(payload.name, payload.description, workspace_id=payload.parent_id,
                                                   labels=payload.labels, enforce_quota=True)
    return _dump(project, parent_id=project.workspace_id)


@router.get("/projects/{project_id}")
def get_project(project_id: str, ctx: TenantContext = Depends(require(Permission.read)),
                repo=Depends(get_repository)) -> dict[str, Any]:
    project = repo.for_tenant(ctx).projects.get(project_id)
    if project is None:
        raise not_found()
    return _dump(project, parent_id=project.workspace_id)


@router.put("/projects/{project_id}")
def update_project(project_id: str, payload: NamedInput, ctx: TenantContext = Depends(require(Permission.write)),
                   repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    changes: dict[str, Any] = {"name": payload.name}
    if "description" in payload.model_fields_set:
        changes["description"] = payload.description
    if "parent_id" in payload.model_fields_set:
        changes["workspace_id"] = payload.parent_id
    if payload.labels is not None:
        changes["labels"] = payload.labels
    project = repo.for_tenant(ctx).projects.update(project_id, **changes)
    if project is None:
        raise not_found()
    return _dump(project, parent_id=project.workspace_id)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: str, ctx: TenantContext = Depends(require(Permission.write)),
                   repo=Depends(get_repository)) -> Response:
    if not repo.for_tenant(ctx).projects.delete(project_id):
        raise not_found()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Environments ----------------------------------------------------------------------------------------------
@router.get("/environments")
def list_environments(project_id: str | None = None, ctx: TenantContext = Depends(require(Permission.read)),
                      repo=Depends(get_repository)):
    return [_dump(e) for e in repo.for_tenant(ctx).environments.list(project_id)]


@router.post("/environments", status_code=status.HTTP_201_CREATED)
def create_environment(payload: EnvironmentCreate, ctx: TenantContext = Depends(require(Permission.write)),
                       repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    env_type = EnvironmentType.production if payload.production else EnvironmentType.development
    env = repo.for_tenant(ctx).environments.create(payload.project_id, payload.name, env_type, region=payload.region,
                                                   account_id=payload.account_id, enforce_quota=True)
    if env is None:
        raise not_found()
    return _dump(env)


@router.get("/environments/{environment_id}")
def get_environment(environment_id: str, ctx: TenantContext = Depends(require(Permission.read)),
                    repo=Depends(get_repository)) -> dict[str, Any]:
    env = repo.for_tenant(ctx).environments.get(environment_id)
    if env is None:
        raise not_found()
    return _dump(env)


@router.put("/environments/{environment_id}")
def update_environment(environment_id: str, payload: EnvironmentCreate,
                       ctx: TenantContext = Depends(require(Permission.write)),
                       repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    # project_id and account_id in the body are ignored: an environment keeps its project, and accounts bind
    # through the bind_account path.
    changes: dict[str, Any] = {"name": payload.name}
    if "region" in payload.model_fields_set:
        changes["region"] = payload.region
    if "production" in payload.model_fields_set:
        changes["type"] = EnvironmentType.production if payload.production else EnvironmentType.development
    environments = repo.for_tenant(ctx).environments
    if changes.get("type") == EnvironmentType.development and ctx.role not in PERMISSIONS[Permission.admin]:
        # Demoting a production environment switches off the production-only policy rules, so only admins may.
        current = environments.get(environment_id)
        if current is not None and current.type == EnvironmentType.production:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="insufficient_role")
    env = environments.update(environment_id, **changes)
    if env is None:
        raise not_found()
    return _dump(env)


@router.delete("/environments/{environment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_environment(environment_id: str, ctx: TenantContext = Depends(require(Permission.write)),
                       repo=Depends(get_repository)) -> Response:
    if not repo.for_tenant(ctx).environments.delete(environment_id):
        raise not_found()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Audit -----------------------------------------------------------------------------------------------------
@router.get("/audit/events")
def list_audit_events(resource_type: str | None = None, resource_id: str | None = None, after_seq: int = 0,
                      ctx: TenantContext = Depends(require(Permission.read)), repo=Depends(get_repository)):
    events = repo.for_tenant(ctx).audit.list(resource_type, resource_id)
    return [_dump(e, ts=e.created_at.isoformat()) for e in events if e.seq > after_seq]


__all__ = ["router"]
