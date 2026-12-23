"""Day-2 operations as normal changes: scale, config change and upgrade create blueprint version N+1 and a plan run;
destroy creates a plan run on the latest blueprint. Approval and apply stay on the deployment routes."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict

from dpe.secrets import Redactor
from dpe.tenancy import TenantContext
from dpe_api.dependencies import get_redactor, get_repository, get_runner, get_tenant_state
from dpe_api.guards import Permission, check_body_tenant, not_found, require
from dpe_api.incidents.diff import DiffError, build_day2_components
from dpe_api.incidents.runs import precheck, start_plan_run
from dpe_api.routes_deployments import _blueprint_body, _conflict, _plaintext_secret_paths, _run_body
from dpe_api.tenant_state import TenantState

router = APIRouter(prefix="/v1")


class Day2Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["scale", "config_change", "upgrade", "destroy"]
    component: str | None = None
    settings: dict[str, Any] | None = None
    version: str | None = None
    tenant_id: str | None = None


@router.post("/environments/{environment_id}/day2-changes", status_code=status.HTTP_202_ACCEPTED)
def day2_change(environment_id: str, payload: Day2Change, background_tasks: BackgroundTasks,
                ctx: TenantContext = Depends(require(Permission.write)), repo=Depends(get_repository),
                state: TenantState = Depends(get_tenant_state), runner=Depends(get_runner),
                redactor: Redactor = Depends(get_redactor)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    tenant_repo = repo.for_tenant(ctx)
    environment = tenant_repo.environments.get(environment_id)
    if environment is None:
        raise not_found()
    latest = tenant_repo.blueprints.latest(environment.id)
    if latest is None:
        raise _conflict("no_blueprint", "The environment has no blueprint")
    if _plaintext_secret_paths(payload.settings or {}):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"rule_id": "PLAINTEXT_SECRET",
                                    "message": "Use a SecretRef mapping instead of a plaintext secret value"})
    blueprint = latest
    if payload.operation != "destroy":
        try:
            components = build_day2_components(latest.components, payload.operation, payload.component,
                                               payload.settings, payload.version)
        except DiffError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                                detail={"code": "invalid_day2_change", "message": str(exc)}) from None
        precheck(tenant_repo, environment)
        blueprint = tenant_repo.blueprints.create_version(latest.project_id, environment.id, components,
                                                          latest.constraints)
        if blueprint is None:
            raise not_found()
    run = start_plan_run(tenant_repo, ctx, state, redactor, runner, background_tasks, blueprint, environment,
                         extra_outputs={"day2_operation": payload.operation})
    return {"operation": payload.operation, "blueprint": _blueprint_body(blueprint, redactor),
            "run": _run_body(run, state, redactor)}
