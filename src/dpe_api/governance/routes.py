"""Governance routes: profiles, promotion path, freezes and change requests (rest-api-v1.yaml, governance tag)."""

from __future__ import annotations
import re
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from dpe.tenancy import TenantContext
from dpe_api.dependencies import get_repository
from dpe_api.governance import evidence as evidence_bundle
from dpe_api.governance.deps import get_governance
from dpe_api.governance.models import GovernanceProfile
from dpe_api.governance.profiles import default_profile, validate_profile
from dpe_api.governance.service import GovernanceService, profile_from_record
from dpe_api.governance.servicenow.hosts import host_allowed
from dpe_api.governance.servicenow.mapping import SERVICENOW, TERMINAL_KEYS, MappingError, ServiceNowMapping
from dpe_api.governance.servicenow.package import ImplementationPackage
from dpe_api.guards import Permission, check_body_tenant, check_secret_ref, not_found, require
from dpe_store.models import SecretRef

router = APIRouter(prefix="/v1")
DEFAULT_PROFILE_ID = "default"
_TICKET_NUMBER = re.compile(r"^[A-Za-z0-9_-]{1,64}\Z")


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


class ServiceNowInput(BaseModel):
    instance_url: str
    client_ref: SecretRef
    field_mapping: dict[str, str] = Field(default_factory=dict)
    state_mapping: dict[str, str] = Field(default_factory=dict)
    default_change_type: str = "normal"
    tenant_id: str | None = None


class PackageInput(BaseModel):
    tenant_id: str | None = None


class TicketInput(BaseModel):
    ticket_ref: str | None = None
    tenant_id: str | None = None


def _unprocessable(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": code, "message": message})


def _change_request_body(record: Any, gov: GovernanceService) -> dict[str, Any]:
    body = record.model_dump(mode="json")
    result = gov.gate_result(record)
    body["unmet_conditions"] = list(result.unmet) if result is not None else []
    if result is not None and result.predecessor is not None:
        body["unmet_detail"] = {"predecessor": result.predecessor}
    return body


# Profiles --------------------------------------------------------------------------------------------------
@router.get("/governance/profiles/{environment_id}")
def get_profile(
    environment_id: str,
    ctx: TenantContext = Depends(require(Permission.read)),
    repo=Depends(get_repository),
    gov: GovernanceService = Depends(get_governance),
) -> dict[str, Any]:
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
def put_profile(
    environment_id: str,
    payload: ProfileInput,
    ctx: TenantContext = Depends(require(Permission.admin)),
    repo=Depends(get_repository),
    gov: GovernanceService = Depends(get_governance),
) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    tenant_repo = repo.for_tenant(ctx)
    environment = None
    if environment_id != DEFAULT_PROFILE_ID:
        environment = tenant_repo.environments.get(environment_id)
        if environment is None:
            raise not_found()
    profile = GovernanceProfile(**payload.model_dump(exclude={"tenant_id"}))
    validate_profile(profile, environment.type if environment else None)
    record = tenant_repo.governance_profiles.set(
        environment.id if environment else None, **profile.model_dump(mode="json")
    )
    if record is None:
        raise not_found()
    if environment is None:
        return profile.model_dump(mode="json")
    return gov.resolved_profile(environment).model_dump(mode="json")


# Promotion path --------------------------------------------------------------------------------------------
@router.get("/projects/{project_id}/promotion-path")
def get_promotion_path(
    project_id: str, ctx: TenantContext = Depends(require(Permission.read)), repo=Depends(get_repository)
) -> dict[str, Any]:
    tenant_repo = repo.for_tenant(ctx)
    if tenant_repo.projects.get(project_id) is None:
        raise not_found()
    path = tenant_repo.promotion_paths.get(project_id)
    return {"project_id": project_id, "ordered_environment_ids": list(path.ordered_environment_ids) if path else []}


@router.put("/projects/{project_id}/promotion-path")
def put_promotion_path(
    project_id: str,
    payload: PromotionPathInput,
    ctx: TenantContext = Depends(require(Permission.admin)),
    repo=Depends(get_repository),
):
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
def create_freeze(
    payload: FreezeInput, ctx: TenantContext = Depends(require(Permission.admin)), repo=Depends(get_repository)
) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    if payload.end < payload.start:
        raise _unprocessable("invalid_freeze", "A freeze must end after it starts")
    freeze = repo.for_tenant(ctx).freezes.create(payload.environment_ids, payload.start, payload.end, payload.reason)
    if freeze is None:
        raise not_found()
    return freeze.model_dump(mode="json")


# Change requests -------------------------------------------------------------------------------------------
@router.post("/change-requests", status_code=status.HTTP_201_CREATED)
def create_change_request(
    payload: ChangeRequestInput,
    ctx: TenantContext = Depends(require(Permission.write)),
    gov: GovernanceService = Depends(get_governance),
) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    record = gov.create_change_request(
        payload.environment_id, payload.plan_run_id, payload.blueprint_version, payload.ticket_ref
    )
    return _change_request_body(record, gov)


@router.get("/change-requests/{change_request_id}")
def get_change_request(
    change_request_id: str,
    ctx: TenantContext = Depends(require(Permission.read)),
    repo=Depends(get_repository),
    gov: GovernanceService = Depends(get_governance),
):
    record = repo.for_tenant(ctx).change_requests.get(change_request_id)
    if record is None:
        raise not_found()
    return _change_request_body(record, gov)


@router.get("/change-requests/{change_request_id}/evidence")
def get_evidence(
    change_request_id: str,
    ctx: TenantContext = Depends(require(Permission.read)),
    repo=Depends(get_repository),
) -> dict[str, Any]:
    """The stored bundle, exported after its checksum is recomputed. 404 until the change request is closed."""
    stored = repo.for_tenant(ctx).evidence.get_for(change_request_id)
    if stored is None:
        raise not_found()
    bundle = evidence_bundle.EvidenceBundle(stored.content, stored.checksum, stored.content.get("notice", ""))
    if not evidence_bundle.verify(bundle):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "evidence_integrity_failed", "message": "The stored bundle fails its checksum"},
        )
    return evidence_bundle.export(bundle)


@router.post("/change-requests/{change_request_id}/break-glass")
def break_glass(
    change_request_id: str,
    payload: BreakGlassInput,
    ctx: TenantContext = Depends(require(Permission.admin)),
    gov: GovernanceService = Depends(get_governance),
) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    record, task = gov.request_break_glass(change_request_id, payload.reason)
    body = _change_request_body(record, gov)
    body["review_task_id"] = task.id
    return body


# ServiceNow integration, package and ticket ---------------------------------------------------------------
def _instance_url(value: str) -> str:
    parts = urlsplit(value.strip())
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise _unprocessable("invalid_instance_url", "instance_url must be an https URL without credentials")
    if not host_allowed(parts.hostname):
        raise _unprocessable(
            "servicenow_host_not_allowed",
            "instance_url must be a *.service-now.com host or a host the platform administrator allowed",
        )
    return f"https://{parts.netloc}"


@router.put("/integrations/servicenow")
def put_servicenow(
    payload: ServiceNowInput, ctx: TenantContext = Depends(require(Permission.admin)), repo=Depends(get_repository)
) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    if payload.client_ref.scope != ctx.tenant_id:
        raise _unprocessable("secret_scope_mismatch", "client_ref must be scoped to your tenant")
    check_secret_ref(ctx, payload.client_ref)
    url = _instance_url(payload.instance_url)
    for key, canonical in TERMINAL_KEYS.items():
        if payload.state_mapping.get(key, canonical) != canonical:
            raise _unprocessable("invalid_mapping", f"state {key} is closed or cancelled and cannot be remapped")
    try:
        ServiceNowMapping(payload.field_mapping, payload.state_mapping, payload.default_change_type)
    except MappingError as exc:
        raise _unprocessable("invalid_mapping", str(exc)) from None
    config = {
        "instance_url": url,
        "field_mapping": payload.field_mapping,
        "state_mapping": payload.state_mapping,
        "default_change_type": payload.default_change_type,
    }
    record = repo.for_tenant(ctx).integrations.put(SERVICENOW, config, payload.client_ref)
    return {
        "kind": record.kind,
        **record.config,
        "client_ref": record.secret_ref.model_dump(mode="json"),
        "updated_at": record.updated_at.isoformat(),
    }


def _package_body(record: Any) -> dict[str, Any]:
    return {
        "id": record.id,
        "change_request_id": record.change_request_id,
        "version": record.version,
        "checksum": record.checksum,
        "ticket_ref": record.ticket_ref,
        "package": record.content,
    }


@router.post("/change-requests/{change_request_id}/package", status_code=status.HTTP_201_CREATED)
def create_package(
    change_request_id: str,
    payload: PackageInput | None = None,
    ctx: TenantContext = Depends(require(Permission.write)),
    repo=Depends(get_repository),
    gov: GovernanceService = Depends(get_governance),
) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id if payload else None)
    record = repo.for_tenant(ctx).change_requests.get(change_request_id)
    if record is None:
        raise not_found()
    return _package_body(gov.build_package(record))


@router.get("/change-requests/{change_request_id}/package")
def get_package(
    change_request_id: str,
    format: Literal["json", "csv", "md"] = Query("json"),
    ctx: TenantContext = Depends(require(Permission.read)),
    repo=Depends(get_repository),
):
    tenant_repo = repo.for_tenant(ctx)
    if tenant_repo.change_requests.get(change_request_id) is None:
        raise not_found()
    stored = tenant_repo.packages.latest(change_request_id)
    if stored is None:
        raise not_found()
    pkg = ImplementationPackage.model_validate(stored.content)
    if format == "csv":
        return Response(pkg.to_import_csv(), media_type="text/csv")
    if format == "md":
        return Response(pkg.to_markdown(), media_type="text/markdown")
    return pkg.to_table_json()


@router.post("/change-requests/{change_request_id}/ticket")
def attach_ticket(
    change_request_id: str,
    payload: TicketInput,
    ctx: TenantContext = Depends(require(Permission.write)),
    repo=Depends(get_repository),
    gov: GovernanceService = Depends(get_governance),
) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    if payload.ticket_ref is not None and not _TICKET_NUMBER.match(payload.ticket_ref):
        raise _unprocessable("invalid_ticket_ref", "ticket_ref must be a ticket number")
    record = repo.for_tenant(ctx).change_requests.get(change_request_id)
    if record is None:
        raise not_found()
    return _change_request_body(gov.attach_ticket(record, payload.ticket_ref), gov)
