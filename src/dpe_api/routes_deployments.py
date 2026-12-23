"""Tenant-scoped blueprint and deployment lifecycle routes: plan, approve, apply, destroy, cancel, logs."""
from __future__ import annotations
import json
import os
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel

from dpe.secrets import REDACTED, _SENSITIVE_KEY_MARKERS, Redactor
from dpe.tenancy import ActorType, TenantContext
from dpe_api.blueprints import error_payloads, get_provider_registry, resolve_provider_id, validate_blueprint
from dpe_api.dependencies import get_job_queue, get_redactor, get_repository, get_runner, get_tenant_state
from dpe_api.governance.deps import get_governance
from dpe_api.governance.service import GovernanceService
from dpe_api.guards import Permission, check_body_tenant, not_found, require, separation_of_duties_ok
from dpe_api.jobs import _write_api_config_file
from dpe_api.policy_engine import Subject, evaluate, first_blocking
from dpe_api.quotas import check_quota, estimate_cost
from dpe_api.tenant_state import TenantState
from dpe_store import ImmutableRecordError, InvalidTransitionError, StoreError
from dpe_store.models import (
    ApprovalDecision, ApprovalType, ConnectionStatus, RunAction, RunStatus, StateBackendStatus,
)
from dpe_worker.service import cancel_run

router = APIRouter(prefix="/v1")


class BlueprintCreate(BaseModel):
    project_id: str
    environment_id: str
    components: list[dict[str, Any]]
    constraints: dict[str, Any] = {}
    provider_id: str | None = None
    tenant_id: str | None = None


class PlanRequest(BaseModel):
    blueprint_id: str
    blueprint_version: int
    account_id: str | None = None
    tenant_id: str | None = None


class ApplyRequest(BaseModel):
    plan_run_id: str
    blueprint_version: int
    change_request_id: str | None = None
    tenant_id: str | None = None


class Decision(BaseModel):
    comment: str = ""
    type: ApprovalType = ApprovalType.apply
    tenant_id: str | None = None


def _is_sensitive(key: Any) -> bool:
    return any(marker in str(key).lower() for marker in _SENSITIVE_KEY_MARKERS)


def mask(data: Any, redactor: Redactor, plain_strings_only: bool = False) -> Any:
    """Mask sensitive keys and registered secret values. With ``plain_strings_only``, only string values under
    sensitive keys are masked, so SecretRef mappings stay readable."""
    if isinstance(data, dict):
        out = {}
        for key, value in data.items():
            if _is_sensitive(key) and (not plain_strings_only or isinstance(value, str)):
                out[key] = REDACTED
            else:
                out[key] = mask(value, redactor, plain_strings_only)
        return out
    if isinstance(data, list):
        return [mask(v, redactor, plain_strings_only) for v in data]
    if isinstance(data, str):
        return redactor.redact_text(data)
    return data


def _plaintext_secret_paths(data: Any, path: str = "") -> list[str]:
    """Paths of non-empty string values under sensitive keys. SecretRef mappings are not strings and pass."""
    found: list[str] = []
    if isinstance(data, dict):
        for key, value in data.items():
            here = f"{path}.{key}" if path else str(key)
            if _is_sensitive(key) and isinstance(value, str) and value:
                found.append(here)
            else:
                found.extend(_plaintext_secret_paths(value, here))
    elif isinstance(data, list):
        for index, value in enumerate(data):
            found.extend(_plaintext_secret_paths(value, f"{path}[{index}]"))
    return found


def _conflict(code: str, message: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": code, "message": message, **extra})


def _blueprint_body(blueprint: Any, redactor: Redactor) -> dict[str, Any]:
    body = blueprint.model_dump(mode="json")
    body["components"] = mask(body["components"], redactor, True)
    body["constraints"] = mask(body["constraints"], redactor, True)
    return body


def _run_body(run: Any, state: TenantState, redactor: Redactor) -> dict[str, Any]:
    body = run.model_dump(mode="json")
    body["outputs"] = mask(body["outputs"], redactor)
    body["error"] = redactor.redact_text(body["error"]) if body["error"] else None
    body["policy_results"] = state.get_evaluation(run.tenant_id, run.id)
    return body


def _approval_body(approval: Any, redactor: Redactor) -> dict[str, Any]:
    body = approval.model_dump(mode="json")
    body["comment"] = redactor.redact_text(body["comment"])
    return body


def run_job(tenant_repo: Any, state: TenantState, redactor: Redactor, runner: Any, run: Any, blueprint: Any,
            action: str) -> None:
    """Runs in the background with the run's own tenant-bound repository. Outputs and logs pass the Redactor."""
    tenant_id = run.tenant_id

    def log(message: str, level: str = "info") -> None:
        state.append_log(tenant_id, run.id, redactor.redact_text(message), level)

    try:
        tenant_repo.runs.transition(run.id, RunStatus.running)
    except StoreError:
        return  # cancelled or already finished
    config: dict[str, Any] = {"components": blueprint.components, **blueprint.constraints}
    if action == RunAction.destroy.value:
        config["destroy"] = True
    log(f"starting {action} with config: {json.dumps(mask(config, redactor))}")
    work_dir = os.path.join(os.getenv("DPE_WORK_ROOT", "deploy_workdir"), tenant_id, run.project_id,
                            run.environment_id)
    try:
        config_path = _write_api_config_file(run.id, config, work_dir)
        result = runner(config_path=config_path, working_dir=work_dir, plan_only=(action == RunAction.plan.value))
        current = tenant_repo.runs.get(run.id)
        outputs = mask({**(current.outputs if current else {}), **result.get("outputs", {})}, redactor)
        tenant_repo.runs.transition(run.id, RunStatus.succeeded, outputs=outputs)
        log(f"{action} completed")
    except StoreError:
        log(f"{action} stopped: run is no longer active", "warning")
    except Exception as exc:  # the runner is external code; any failure fails the run
        try:
            tenant_repo.runs.transition(run.id, RunStatus.failed, error=redactor.redact_text(str(exc)))
        except StoreError:
            pass
        log(f"{action} failed", "error")


def _active_account_check(tenant_repo: Any, environment: Any, requested_account_id: str | None) -> None:
    if requested_account_id is not None and requested_account_id != environment.account_id:
        raise _conflict("account_mismatch", "The requested account is not the account bound to the environment")
    account = tenant_repo.accounts.get(environment.account_id) if environment.account_id else None
    if account is None or account.status != ConnectionStatus.active:
        raise _conflict("account_mismatch", "The environment has no active account bound")


def _state_backend_check(tenant_repo: Any, environment: Any) -> None:
    """Queue mode only: the worker refuses a run without an active state backend, so refuse it at the door."""
    record = tenant_repo.state_backends.get_for_environment(environment.id)
    if record is None or record.status != StateBackendStatus.active:
        raise _conflict("state_backend_not_active", "The environment has no active state backend")


def _enqueue(queue: Any, tenant_repo: Any, run: Any, ctx: TenantContext) -> None:
    """Hand the run to the worker. A failed enqueue fails the run so it is not left queued with no job."""
    try:
        queue.enqueue(run.id, ctx)
    except Exception:
        try:
            tenant_repo.runs.transition(run.id, RunStatus.failed, error="enqueue_failed")
        except StoreError:
            pass
        raise


# Blueprints ------------------------------------------------------------------------------------------------

@router.post("/blueprints", status_code=status.HTTP_201_CREATED)
def create_blueprint(payload: BlueprintCreate, ctx: TenantContext = Depends(require(Permission.write)),
                     repo=Depends(get_repository), redactor: Redactor = Depends(get_redactor),
                     registry=Depends(get_provider_registry)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    if _plaintext_secret_paths({"components": payload.components, "constraints": payload.constraints}):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"rule_id": "PLAINTEXT_SECRET",
                                    "message": "Use a SecretRef mapping instead of a plaintext secret value"})
    provider_id = resolve_provider_id(repo.for_tenant(ctx), payload.project_id, payload.provider_id)
    errors = validate_blueprint(payload.components, payload.constraints, provider_id, registry)
    if errors:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"code": "blueprint_invalid", "errors": error_payloads(errors, redactor)})
    blueprint = repo.for_tenant(ctx).blueprints.create_version(payload.project_id, payload.environment_id,
                                                               payload.components, payload.constraints)
    if blueprint is None:
        raise not_found()
    return _blueprint_body(blueprint, redactor)


@router.get("/blueprints/{blueprint_id}/versions")
def list_blueprint_versions(blueprint_id: str, ctx: TenantContext = Depends(require(Permission.read)),
                            repo=Depends(get_repository), redactor: Redactor = Depends(get_redactor)):
    tenant_repo = repo.for_tenant(ctx)
    blueprint = tenant_repo.blueprints.get(blueprint_id)
    if blueprint is None:
        raise not_found()
    return [_blueprint_body(b, redactor) for b in tenant_repo.blueprints.versions(blueprint.environment_id)]


# Deployments -----------------------------------------------------------------------------------------------

@router.post("/deployments/plan", status_code=status.HTTP_202_ACCEPTED)
def plan(payload: PlanRequest, background_tasks: BackgroundTasks,
         ctx: TenantContext = Depends(require(Permission.write)), repo=Depends(get_repository),
         state: TenantState = Depends(get_tenant_state), runner=Depends(get_runner),
         redactor: Redactor = Depends(get_redactor), queue=Depends(get_job_queue)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    tenant_repo = repo.for_tenant(ctx)
    blueprint = tenant_repo.blueprints.get(payload.blueprint_id)
    if blueprint is None:
        raise not_found()
    if blueprint.version != payload.blueprint_version:
        raise _conflict("plan_stale", "blueprint_version does not match the blueprint")
    environment = tenant_repo.environments.get(blueprint.environment_id)
    if environment is None:
        raise not_found()
    check_quota(tenant_repo, "concurrent_runs")
    _active_account_check(tenant_repo, environment, payload.account_id)
    if queue is not None:
        _state_backend_check(tenant_repo, environment)
    run = tenant_repo.runs.create(blueprint.id, RunAction.plan, enforce_quota=True)
    if run is None:
        raise not_found()
    tenant_repo.usage.record("run.plan", 1, run.id)
    subject = Subject(blueprint.components, blueprint.constraints, environment.type.value, ctx.actor_type)
    state.set_evaluation(ctx.tenant_id, run.id, evaluate(subject, state.get_policies(ctx.tenant_id)))
    run = tenant_repo.runs.update(run.id, outputs={"cost_estimate": estimate_cost(blueprint.components)}) or run
    if queue is not None:
        _enqueue(queue, tenant_repo, run, ctx)
    else:
        background_tasks.add_task(run_job, tenant_repo, state, redactor, runner, run, blueprint,
                                  RunAction.plan.value)
    return _run_body(run, state, redactor)


def _start_change(action: RunAction, payload: ApplyRequest, background_tasks: BackgroundTasks, ctx: TenantContext,
                  repo: Any, state: TenantState, runner: Any, redactor: Redactor,
                  gov: GovernanceService, queue: Any = None) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    tenant_repo = repo.for_tenant(ctx)
    plan_run = tenant_repo.runs.get(payload.plan_run_id)
    if plan_run is None:
        raise not_found()
    matching = [a for a in tenant_repo.approvals.list(plan_run.id) if a.type.value == action.value]
    approved = [a for a in matching if a.decision == ApprovalDecision.approved]
    approval = (approved or matching or [None])[-1]
    decision = gov.governed_check_apply(plan_run, approval, payload.blueprint_version, action.value,
                                        payload.change_request_id)
    if not decision.allowed:
        extra: dict[str, Any] = {"unmet": list(decision.unmet)} if decision.unmet else {}
        if decision.detail:
            extra["detail"] = decision.detail
        raise _conflict(decision.code or "approval_required", f"{action.value} is not allowed: {decision.code}",
                        **extra)
    blueprint = tenant_repo.blueprints.get(plan_run.blueprint_id)
    environment = tenant_repo.environments.get(plan_run.environment_id)
    if blueprint is None or environment is None:
        raise not_found()
    check_quota(tenant_repo, "concurrent_runs")
    _active_account_check(tenant_repo, environment, None)
    if queue is not None:
        _state_backend_check(tenant_repo, environment)
    run = tenant_repo.runs.create(blueprint.id, action, plan_run_id=plan_run.id, incident_id=plan_run.incident_id,
                                  enforce_quota=True)
    if run is None:
        raise not_found()
    change_request_id = gov.after_apply_started(plan_run, run, action.value, payload.change_request_id)
    if queue is not None:
        _enqueue(queue, tenant_repo, run, ctx)
    else:
        background_tasks.add_task(run_job, tenant_repo, state, redactor, runner, run, blueprint, action.value)
    if change_request_id is not None:  # close the change request and store its evidence once the run ends
        background_tasks.add_task(gov.finalize_quietly, change_request_id)
    return _run_body(run, state, redactor)


@router.post("/deployments/apply", status_code=status.HTTP_202_ACCEPTED)
def apply(payload: ApplyRequest, background_tasks: BackgroundTasks,
          ctx: TenantContext = Depends(require(Permission.write)), repo=Depends(get_repository),
          state: TenantState = Depends(get_tenant_state), runner=Depends(get_runner),
          redactor: Redactor = Depends(get_redactor), gov: GovernanceService = Depends(get_governance),
          queue=Depends(get_job_queue)) -> dict[str, Any]:
    return _start_change(RunAction.apply, payload, background_tasks, ctx, repo, state, runner, redactor, gov, queue)


@router.post("/deployments/destroy", status_code=status.HTTP_202_ACCEPTED)
def destroy(payload: ApplyRequest, background_tasks: BackgroundTasks,
            ctx: TenantContext = Depends(require(Permission.write)), repo=Depends(get_repository),
            state: TenantState = Depends(get_tenant_state), runner=Depends(get_runner),
            redactor: Redactor = Depends(get_redactor), gov: GovernanceService = Depends(get_governance),
            queue=Depends(get_job_queue)) -> dict[str, Any]:
    return _start_change(RunAction.destroy, payload, background_tasks, ctx, repo, state, runner, redactor, gov,
                         queue)


@router.get("/deployments/{run_id}")
def get_deployment(run_id: str, ctx: TenantContext = Depends(require(Permission.read)), repo=Depends(get_repository),
                   state: TenantState = Depends(get_tenant_state), redactor: Redactor = Depends(get_redactor)):
    run = repo.for_tenant(ctx).runs.get(run_id)
    if run is None:
        raise not_found()
    return _run_body(run, state, redactor)


def _decide(run_id: str, payload: Decision, decision: ApprovalDecision, ctx: TenantContext, repo: Any,
            state: TenantState, redactor: Redactor) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    if ctx.actor_type == ActorType.agent:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="agents_cannot_approve")
    tenant_repo = repo.for_tenant(ctx)
    run = tenant_repo.runs.get(run_id)
    if run is None:
        raise not_found()
    if run.action != RunAction.plan or run.status != RunStatus.succeeded:
        raise _conflict("plan_not_succeeded", "Only a succeeded plan run can be approved or rejected")
    if decision == ApprovalDecision.approved:
        if not state.has_evaluation(ctx.tenant_id, run.id):
            raise _conflict("policy_evaluation_missing",
                            "No policy evaluation is recorded for this plan; run a new plan")
        blocking = first_blocking(state.get_evaluation(ctx.tenant_id, run.id))
        if blocking is not None:
            raise _conflict("policy_blocking", blocking["message"], rule_id=blocking["rule_id"],
                            remediation=blocking["remediation"])
    if not separation_of_duties_ok(repo, ctx, run.requested_by):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="separation_of_duties")
    approval = tenant_repo.approvals.create(run.id, payload.type)
    if approval is None:
        raise not_found()
    decided = tenant_repo.approvals.decide(approval.id, decision, redactor.redact_text(payload.comment))
    return _approval_body(decided or approval, redactor)


@router.post("/deployments/{run_id}/approve")
def approve(run_id: str, payload: Decision | None = None, ctx: TenantContext = Depends(require(Permission.approve)),
            repo=Depends(get_repository), state: TenantState = Depends(get_tenant_state),
            redactor: Redactor = Depends(get_redactor)) -> dict[str, Any]:
    return _decide(run_id, payload or Decision(), ApprovalDecision.approved, ctx, repo, state, redactor)


@router.post("/deployments/{run_id}/reject")
def reject(run_id: str, payload: Decision | None = None, ctx: TenantContext = Depends(require(Permission.approve)),
           repo=Depends(get_repository), state: TenantState = Depends(get_tenant_state),
           redactor: Redactor = Depends(get_redactor)) -> dict[str, Any]:
    return _decide(run_id, payload or Decision(), ApprovalDecision.rejected, ctx, repo, state, redactor)


@router.post("/deployments/{run_id}/cancel")
def cancel(run_id: str, ctx: TenantContext = Depends(require(Permission.write)), repo=Depends(get_repository),
           state: TenantState = Depends(get_tenant_state), redactor: Redactor = Depends(get_redactor),
           queue=Depends(get_job_queue)):
    tenant_repo = repo.for_tenant(ctx)
    if queue is not None:
        current = tenant_repo.runs.get(run_id)
        if current is None:
            raise not_found()
        if not cancel_run(queue, repo, ctx, run_id):
            raise _conflict("invalid_transition", f"{current.status.value} -> cancelled is not allowed")
        return _run_body(tenant_repo.runs.get(run_id) or current, state, redactor)
    try:
        run = tenant_repo.runs.transition(run_id, RunStatus.cancelled)
    except (InvalidTransitionError, ImmutableRecordError) as exc:
        raise _conflict("invalid_transition", redactor.redact_text(str(exc))) from None
    if run is None:
        raise not_found()
    return _run_body(run, state, redactor)


@router.get("/deployments/{run_id}/logs")
def get_logs(run_id: str, after_seq: int = 0, ctx: TenantContext = Depends(require(Permission.read)),
             repo=Depends(get_repository), state: TenantState = Depends(get_tenant_state),
             queue=Depends(get_job_queue)):
    tenant_repo = repo.for_tenant(ctx)
    if tenant_repo.runs.get(run_id) is None:
        raise not_found()
    if queue is not None:  # the worker writes redacted lines to run_logs
        return [{"seq": line.seq, "ts": line.created_at.isoformat(), "level": line.level, "message": line.message}
                for line in tenant_repo.run_logs.list(run_id, after_seq=after_seq)]
    return state.logs(ctx.tenant_id, run_id, after_seq)
