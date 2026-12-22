"""Per-tenant quotas, usage and cost estimates. Quotas and usage are returned only to the owning tenant."""
from __future__ import annotations
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from dpe.tenancy import TenantContext
from dpe_api.dependencies import get_repository
from dpe_api.guards import Permission, check_body_tenant, require
from dpe_store import QuotaExceededError as QuotaExceeded
from dpe_store.models import RunStatus

QUOTA_NAMES = ("projects", "environments", "concurrent_runs", "agent_calls")

router = APIRouter(prefix="/v1")

# Static monthly estimate in USD per component type. A placeholder until provider adapters price the plan.
COST_TABLE: dict[str, float] = {
    "streaming": 450.0, "kafka": 450.0, "relational": 300.0, "database": 300.0, "search": 600.0,
    "object_storage": 50.0, "storage": 50.0, "compute": 250.0, "spark": 400.0, "observability": 150.0,
}
DEFAULT_COMPONENT_COST = 100.0


class QuotaInput(BaseModel):
    name: str
    limit: int = Field(ge=0)
    tenant_id: str | None = None


def quota_used(tenant_repo: Any, name: str) -> int:
    if name == "projects":
        return tenant_repo.projects.count()
    if name == "environments":
        return len(tenant_repo.environments.list())
    if name == "concurrent_runs":
        active = (RunStatus.queued, RunStatus.running)
        return sum(len(tenant_repo.runs.list(status=state)) for state in active)
    if name == "agent_calls":
        return int(sum(u.quantity for u in tenant_repo.usage.list("agent.call")))
    return 0


def check_quota(tenant_repo: Any, name: str) -> None:
    """Early, non-authoritative check: raise QuotaExceeded when ``name`` is at the tenant's limit. No quota = unlimited.

    The authoritative check is ``create(..., enforce_quota=True)`` on the repository, atomic with the insert. Routes
    call this only where a 429 must come before another error."""
    quota = tenant_repo.quotas.get(name)
    if quota is not None and quota_used(tenant_repo, name) >= quota.limit:
        raise QuotaExceeded(name, quota.limit)


def estimate_cost(components: list[dict[str, Any]]) -> dict[str, Any]:
    items = []
    for component in components:
        kind = str(component.get("type", "unknown"))
        items.append({"type": kind, "monthly_usd": COST_TABLE.get(kind, DEFAULT_COMPONENT_COST)})
    return {"currency": "USD", "monthly_usd": sum(i["monthly_usd"] for i in items), "items": items}


@router.put("/quotas")
def put_quota(payload: QuotaInput, ctx: TenantContext = Depends(require(Permission.admin)),
              repo=Depends(get_repository)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    if payload.name not in QUOTA_NAMES:
        raise ValueError(f"unknown quota {payload.name}; expected one of {', '.join(QUOTA_NAMES)}")
    quota = repo.for_tenant(ctx).quotas.set(payload.name, payload.limit)
    return {"name": quota.name, "limit": quota.limit}


@router.get("/usage")
def get_usage(ctx: TenantContext = Depends(require(Permission.read)), repo=Depends(get_repository)) -> dict[str, Any]:
    tenant_repo = repo.for_tenant(ctx)
    records = tenant_repo.usage.list()
    totals: dict[str, float] = {}
    for record in records:
        totals[record.kind] = totals.get(record.kind, 0) + record.quantity
    return {
        "records": [{"kind": r.kind, "quantity": r.quantity, "resource_id": r.resource_id,
                     "ts": r.created_at.isoformat()} for r in records],
        "totals": totals,
        "quotas": [{"name": q.name, "limit": q.limit, "used": quota_used(tenant_repo, q.name)}
                   for q in tenant_repo.quotas.list()],
    }
