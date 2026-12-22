"""Governance routes: profiles, promotion path, freezes and change requests (rest-api-v1.yaml, governance tag)."""
from __future__ import annotations
from datetime import datetime
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from dpe.tenancy import TenantContext
from dpe_api.dependencies import get_repository
from dpe_api.governance.deps import get_governance
from dpe_api.governance.models import GovernanceProfile
from dpe_api.governance.profiles import default_profile, validate_profile
from dpe_api.governance.service import GovernanceService, profile_from_record
from dpe_api.guards import Permission, check_body_tenant, not_found, require
router = APIRouter(prefix="/v1")
DEFAULT_PROFILE_ID = "default"
class ProfileInput(GovernanceProfile):
    tenant_id: str | None = None
class PromotionPathInput(BaseModel):
    ordered_environment_ids: list[str]
    tenant_id: str | None = None
class FreezeInput(BaseModel):
    environment_ids: list[str] = Field(default_factory=list)
    start: datetime
    end: datetime
    reason: str = ""
    tenant_id: str | None = None
class ChangeRequestInput(BaseModel):
    environment_id: str
    blueprint_version: int
    plan_run_id: str
    ticket_ref: str | None = None
    tenant_id: str | None = None
class BreakGlassInput(BaseModel):
    reason: str
    tenant_id: str | None = None
def _unprocessable(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": code, "message": message})
def _change_request_body(record: Any, gov: GovernanceService) -> dict[str, Any]:
    body = record.model_dump(mode="json")
    body["unmet_conditions"] = gov.unmet_conditions(record)
    return body
# Profiles --------------------------------------------------------------------------------------------------
@router.get("/governance/profiles/{environment_id}")
def get_profile(environment_id: str, ctx: TenantContext = Depends(require(Permission.read)),
                repo=Depends(get_repository), gov: GovernanceService = Depends(get_governance)) -> dict[str, Any]:
    """The effective profile: environment, else tenant default, else built-in. ``default`` is the tenant default."""
    tenant_repo = repo.for_tenant(ctx)
    if environment_id == DEFAULT_PROFILE_ID:
        profile = profile_from_record(tenant_repo.governance_profiles.get(None)) or default_profile(None)
        return profile.model_dump(mode="json")
    environment = tenant_repo.environments.get(environment_id)
    if environment is None:
        raise not_found()
    return gov.resolved_profile(environment).model_dump(mode="json")
@router.put("/governance/profiles/{environment_id}")
def put_profile(environment_id: str, payload: ProfileInput, ctx: TenantContext = Depends(require(Permission.admin)),
                repo=Depends(get_repository), gov: GovernanceService = Depends(get_governance)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    tenant_repo = repo.for_tenant(ctx)
    environment = None
    if environment_id != DEFAULT_PROFILE_ID:
        environment = tenant_repo.environments.get(environment_id)
        if environment is None:
            raise not_found()
    profile = GovernanceProfile(**payload.model_dump(exclude={"tenant_id"}))
    validate_profile(profile, environment.type if environment else None)
    record = tenant_repo.governance_profiles.set(environment.id if environment else None,
                                                 **profile.model_dump(mode="json"))
    if record is None:
        raise not_found()
    if environment is None:
        return profile.model_dump(mode="json")
    return gov.resolved_profile(environment).model_dump(mode="json")
# Promotion path --------------------------------------------------------------------------------------------
@router.get("/projects/{project_id}/promotion-path")
def get_promotion_path(project_id: str, ctx: TenantContext = Depends(require(Permission.read)),
                       repo=Depends(get_repository)) -> dict[str, Any]:
    tenant_repo = repo.for_tenant(ctx)
    if tenant_repo.projects.get(project_id) is None:
        raise not_found()
    path = tenant_repo.promotion_paths.get(project_id)
    return {"project_id": project_id, "ordered_environment_ids": list(path.ordered_environment_ids) if path else []}
@router.put("/projects/{project_id}/promotion-path")
def put_promotion_path(project_id: str, payload: PromotionPathInput,
                       ctx: TenantContext = Depends(require(Permission.admin)), repo=Depends(get_repository)):
    check_body_tenant(ctx, payload.tenant_id)
    tenant_repo = repo.for_tenant(ctx)
    if tenant_repo.projects.get(project_id) is None:
        raise not_found()
    ids = payload.ordered_environment_ids
    if len(set(ids)) != len(ids):
        raise _unprocessable("duplicate_environment", "An environment can appear once in a promotion path")
    for environment_id in ids:
        environment = tenant_repo.environments.get(environment_id)
        if environment is None:
            raise not_found()
        if environment.project_id != project_id:
            raise _unprocessable("environment_not_in_project", "Every environment must belong to the project")
    path = tenant_repo.promotion_paths.set(project_id, ids)
    if path is None:
        raise not_found()
    return {"project_id": project_id, "ordered_environment_ids": list(path.ordered_environment_ids)}
# Freezes ---------------------------------------------------------------------------------------------------
@router.post("/freezes", status_code=status.HTTP_201_CREATED)
def create_freeze(payload: FreezeInput, ctx: TenantContext = Depends(require(Permission.admin)),
                  repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    if payload.end < payload.start:
        raise _unprocessable("invalid_freeze", "A freeze must end after it starts")
    freeze = repo.for_tenant(ctx).freezes.create(payload.environment_ids, payload.start, payload.end, payload.reason)
    if freeze is None:
        raise not_found()
    return freeze.model_dump(mode="json")
# Change requests -------------------------------------------------------------------------------------------
@router.post("/change-requests", status_code=status.HTTP_201_CREATED)
def create_change_request(payload: ChangeRequestInput, ctx: TenantContext = Depends(require(Permission.write)),
                          gov: GovernanceService = Depends(get_governance)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    record = gov.create_change_request(payload.environment_id, payload.plan_run_id, payload.blueprint_version,
                                       payload.ticket_ref)
    return _change_request_body(record, gov)
@router.get("/change-requests/{change_request_id}")
def get_change_request(change_request_id: str, ctx: TenantContext = Depends(require(Permission.read)),
                       repo=Depends(get_repository), gov: GovernanceService = Depends(get_governance)):
    record = repo.for_tenant(ctx).change_requests.get(change_request_id)
    if record is None:
        raise not_found()
    return _change_request_body(record, gov)
@router.post("/change-requests/{change_request_id}/break-glass")
def break_glass(change_request_id: str, payload: BreakGlassInput,
                ctx: TenantContext = Depends(require(Permission.admin)),
                gov: GovernanceService = Depends(get_governance)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    record, task = gov.request_break_glass(change_request_id, payload.reason)
    body = _change_request_body(record, gov)
    body["review_task_id"] = task.id
    return body
