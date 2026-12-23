"""Incident list and detail, analysis, remediation proposals, selection and clearance.

Remediation never executes. Selecting a stored proposal creates blueprint version N+1 and a plan run linked to the
incident. Policy, approval and apply then follow the normal deployment routes.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict

from dpe.secrets import Redactor
from dpe.tenancy import TenantContext
from dpe_agents.service import AgentService
from dpe_api.dependencies import get_redactor, get_repository, get_runner, get_tenant_state
from dpe_api.guards import Permission, check_body_tenant, not_found, require
from dpe_api.incidents.bodies import incident_body, remediation_body
from dpe_api.incidents.clearance import (
    NoCompletedRemediationError, ObservationSource, evaluate_clearance, window_seconds,
)
from dpe_api.incidents.dependencies import (
    HealthGateway, get_agent_service, get_clock, get_gateway, get_observation_source,
)
from dpe_api.incidents.diff import DiffError, StaleDiffError, apply_blueprint_diff
from dpe_api.incidents.runs import precheck, start_plan_run
from dpe_api.quotas import check_quota
from dpe_api.routes_deployments import _blueprint_body, _conflict, _run_body, mask
from dpe_api.tenant_state import TenantState
from dpe_obs.models import TimeRange
from dpe_store import StoreError
from dpe_store.models import IncidentState

router = APIRouter(prefix="/v1")

EVIDENCE_WINDOW = timedelta(hours=1)


class ProposeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    environment_id: str | None = None
    tenant_id: str | None = None


class TenantBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: str | None = None


def _incident_or_404(tenant_repo: Any, incident_id: str) -> Any:
    incident = tenant_repo.incidents.get(incident_id)
    if incident is None:
        raise not_found()
    return incident


def _evidence(gateway: HealthGateway, ctx: TenantContext, incident: Any, now: datetime) -> tuple[list[dict], str]:
    """Evidence read through the gateway. Only degraded or unhealthy resources contribute evidence."""
    if not incident.resource_id:
        return [], "not_applicable"
    try:
        result = gateway.health(ctx, [incident.resource_id], TimeRange(start=now - EVIDENCE_WINDOW, end=now))
    except Exception:  # noqa: BLE001 - the gateway must never break the flow
        return [], "degraded"
    if result.observability_status != "ok" or not result.data:
        return [], result.observability_status
    items: list[dict] = []
    for health in result.data:
        if health.state not in ("degraded", "unhealthy"):
            continue
        items.extend({"source": e.source, "time": e.observed_at.isoformat(), "metric": e.metric,
                      "value": "" if e.value is None else str(e.value)} for e in health.evidence)
    return items, "ok"


def _analyze(service: AgentService, tenant_repo: Any, gateway: HealthGateway, ctx: TenantContext, incident: Any,
             now: datetime) -> tuple[Any, str]:
    evidence, observability = _evidence(gateway, ctx, incident, now)
    check_quota(tenant_repo, "agent_calls")
    task = service.run("incident_analysis", {"incident_id": incident.id, "title": incident.title,
                                             "evidence": evidence}, ctx)
    return task, observability


@router.get("/incidents")
def list_incidents(state: IncidentState | None = None, ctx: TenantContext = Depends(require(Permission.read)),
                   repo=Depends(get_repository), redactor: Redactor = Depends(get_redactor)) -> list[dict[str, Any]]:
    return [incident_body(i, redactor) for i in repo.for_tenant(ctx).incidents.list(state)]


@router.get("/incidents/{incident_id}")
def get_incident(incident_id: str, ctx: TenantContext = Depends(require(Permission.read)),
                 repo=Depends(get_repository), redactor: Redactor = Depends(get_redactor)) -> dict[str, Any]:
    tenant_repo = repo.for_tenant(ctx)
    incident = _incident_or_404(tenant_repo, incident_id)
    body = incident_body(incident, redactor)
    body["remediations"] = [remediation_body(r, redactor) for r in tenant_repo.remediations.list(incident.id)]
    return body


@router.post("/incidents/{incident_id}/analyze")
def analyze_incident(incident_id: str, ctx: TenantContext = Depends(require(Permission.write)),
                     repo=Depends(get_repository), service: AgentService = Depends(get_agent_service),
                     gateway: HealthGateway = Depends(get_gateway),
                     clock: Callable[[], datetime] = Depends(get_clock)) -> dict[str, Any]:
    tenant_repo = repo.for_tenant(ctx)
    incident = _incident_or_404(tenant_repo, incident_id)
    task, observability = _analyze(service, tenant_repo, gateway, ctx, incident, clock())
    return {"output": task.output, "fallback": task.fallback, "task_id": task.id,
            "observability_status": observability}


@router.post("/incidents/{incident_id}/remediations")
def propose_remediations(incident_id: str, payload: ProposeRequest | None = None,
                         ctx: TenantContext = Depends(require(Permission.write)), repo=Depends(get_repository),
                         service: AgentService = Depends(get_agent_service),
                         gateway: HealthGateway = Depends(get_gateway),
                         redactor: Redactor = Depends(get_redactor),
                         clock: Callable[[], datetime] = Depends(get_clock)) -> list[dict[str, Any]]:
    payload = payload or ProposeRequest()
    check_body_tenant(ctx, payload.tenant_id)
    tenant_repo = repo.for_tenant(ctx)
    incident = _incident_or_404(tenant_repo, incident_id)
    environment_id = incident.environment_id or payload.environment_id
    if not environment_id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"code": "environment_required",
                                    "message": "The incident has no environment; send environment_id"})
    if tenant_repo.environments.get(environment_id) is None:
        raise not_found()
    blueprint = tenant_repo.blueprints.latest(environment_id)
    if blueprint is None:
        raise _conflict("no_blueprint", "The environment has no blueprint")
    analysis, _ = _analyze(service, tenant_repo, gateway, ctx, incident, clock())
    check_quota(tenant_repo, "agent_calls")
    proposal = service.run("remediation", {
        "incident_id": incident.id,
        "blueprint": {"components": mask(blueprint.components, redactor, True)},
        "causes": (analysis.output or {}).get("causes", []),
    }, ctx)
    known = {(r.action_id, r.base_blueprint_version): r for r in tenant_repo.remediations.list(incident.id)}
    result = []
    for action in (proposal.output or {}).get("actions", []):
        stored = known.get((action["id"], blueprint.version))
        if stored is None:
            stored = tenant_repo.remediations.create(
                incident.id, action["id"], environment_id, blueprint.version, action["summary"],
                action["blueprint_diff"], action.get("impact", ""), action.get("risk", "medium"))
        if stored is None:
            raise not_found()
        result.append(remediation_body(stored, redactor))
    return result


@router.get("/incidents/{incident_id}/remediations")
def list_remediations(incident_id: str, ctx: TenantContext = Depends(require(Permission.read)),
                      repo=Depends(get_repository), redactor: Redactor = Depends(get_redactor)):
    tenant_repo = repo.for_tenant(ctx)
    incident = _incident_or_404(tenant_repo, incident_id)
    return [remediation_body(r, redactor) for r in tenant_repo.remediations.list(incident.id)]


@router.post("/incidents/{incident_id}/remediations/{remediation_id}/select", status_code=status.HTTP_202_ACCEPTED)
def select_remediation(incident_id: str, remediation_id: str, background_tasks: BackgroundTasks,
                       payload: TenantBody | None = None, ctx: TenantContext = Depends(require(Permission.write)),
                       repo=Depends(get_repository), state: TenantState = Depends(get_tenant_state),
                       runner=Depends(get_runner), redactor: Redactor = Depends(get_redactor)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id if payload else None)
    tenant_repo = repo.for_tenant(ctx)
    incident = _incident_or_404(tenant_repo, incident_id)
    remediation = tenant_repo.remediations.get(remediation_id)
    if remediation is None or remediation.incident_id != incident.id:
        raise not_found()
    environment = tenant_repo.environments.get(remediation.environment_id)
    if environment is None:
        raise not_found()
    if remediation.state != "proposed":
        raise _conflict("remediation_already_selected", "This remediation was already selected")
    claimed = tenant_repo.remediations.claim_selected(remediation.id)
    if claimed is None:
        raise _conflict("remediation_already_selected", "This remediation was already selected")
    try:
        latest = tenant_repo.blueprints.latest(environment.id)
        stale = _conflict("remediation_stale", "The blueprint changed since the proposal; request new proposals")
        if latest is None or latest.version != remediation.base_blueprint_version:
            raise stale
        try:
            components = apply_blueprint_diff(latest.components, remediation.blueprint_diff)
        except StaleDiffError:
            raise stale from None
        except DiffError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                                detail={"code": "invalid_remediation_diff", "message": str(exc)}) from None
        precheck(tenant_repo, environment)
        blueprint = tenant_repo.blueprints.create_version(latest.project_id, environment.id, components,
                                                          latest.constraints)
        if blueprint is None:
            raise not_found()
        run = start_plan_run(tenant_repo, ctx, state, redactor, runner, background_tasks, blueprint, environment,
                             incident_id=incident.id)
        selected = tenant_repo.remediations.finalize_selected(remediation.id, run.id, blueprint.id) or claimed
    except BaseException:
        _release_claim(tenant_repo, remediation.id)
        raise
    return {"remediation": remediation_body(selected, redactor), "blueprint": _blueprint_body(blueprint, redactor),
            "run": _run_body(run, state, redactor)}


def _release_claim(tenant_repo: Any, remediation_id: str) -> None:
    """Give the claim back when no plan run was created, so the proposal can be selected again."""
    try:
        tenant_repo.remediations.release_claim(remediation_id)
    except StoreError:
        pass  # the claim already carries a run (or the tenant was suspended): nothing to compensate


@router.post("/incidents/{incident_id}/evaluate-clearance")
def evaluate_incident_clearance(incident_id: str, payload: TenantBody | None = None,
                                ctx: TenantContext = Depends(require(Permission.write)),
                                repo=Depends(get_repository), redactor: Redactor = Depends(get_redactor),
                                source: ObservationSource = Depends(get_observation_source),
                                clock: Callable[[], datetime] = Depends(get_clock)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id if payload else None)
    tenant_repo = repo.for_tenant(ctx)
    incident = _incident_or_404(tenant_repo, incident_id)
    tenant = repo.platform.tenants.get(ctx.tenant_id)
    window = window_seconds(tenant.settings if tenant is not None else {})
    try:
        result = evaluate_clearance(ctx, tenant_repo, incident, source, clock(), window)
    except NoCompletedRemediationError:
        raise _conflict("no_completed_remediation",
                        "The incident has no succeeded apply run from a selected remediation") from None
    current = tenant_repo.incidents.get(incident.id) or incident
    return {"status": result.status, "run_id": result.run_id,
            "observe_until": result.observe_until.isoformat() if result.observe_until else None,
            "incident": incident_body(current, redactor)}
