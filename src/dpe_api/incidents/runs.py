"""One adaptor that starts a plan run exactly like ``POST /v1/deployments/plan``. Nothing here applies."""
from __future__ import annotations

from typing import Any

from fastapi import BackgroundTasks

from dpe.secrets import Redactor
from dpe.tenancy import TenantContext
from dpe_api.guards import not_found
from dpe_api.policy_engine import Subject, evaluate
from dpe_api.quotas import check_quota, estimate_cost
from dpe_api.routes_deployments import _active_account_check, run_job
from dpe_api.tenant_state import TenantState
from dpe_store.models import RunAction


def precheck(tenant_repo: Any, environment: Any) -> None:
    """The checks that must pass before a new blueprint version is created for a change."""
    check_quota(tenant_repo, "concurrent_runs")
    _active_account_check(tenant_repo, environment, None)


def start_plan_run(tenant_repo: Any, ctx: TenantContext, state: TenantState, redactor: Redactor, runner: Any,
                   background_tasks: BackgroundTasks, blueprint: Any, environment: Any,
                   incident_id: str | None = None, extra_outputs: dict[str, Any] | None = None) -> Any:
    precheck(tenant_repo, environment)
    run = tenant_repo.runs.create(blueprint.id, RunAction.plan, incident_id=incident_id, enforce_quota=True)
    if run is None:
        raise not_found()
    tenant_repo.usage.record("run.plan", 1, run.id)
    subject = Subject(blueprint.components, blueprint.constraints, environment.type.value, ctx.actor_type)
    state.set_evaluation(ctx.tenant_id, run.id, evaluate(subject, state.get_policies(ctx.tenant_id)))
    outputs = {"cost_estimate": estimate_cost(blueprint.components), **(extra_outputs or {})}
    run = tenant_repo.runs.update(run.id, outputs=outputs) or run
    background_tasks.add_task(run_job, tenant_repo, state, redactor, runner, run, blueprint, RunAction.plan.value)
    return run
