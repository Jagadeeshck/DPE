"""Builders for the Night_Shift worker tests: one tenant with an environment, blueprint, resource and incident."""
from __future__ import annotations
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from dpe.secrets import Redactor, SecretResolver
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_api.incidents.notify import NotificationService
from dpe_obs.sre import OnCallSchedule, OnCallShift, StandingApproval, StandingScope
from dpe_obs.sre.persistent import RepositorySre
from dpe_store.models import SecretRef
from dpe_worker.nightshift import build_nightshift
from dpe_worker.scheduled_main import build_scheduled_tasks

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "access"))
from access_fakes import BACKEND, FakeSender, SecretBackendFake  # noqa: E402

# The stores stamp triage records with the wall clock, so the test clock starts at the real time. Business days
# are only tomorrow's weekday, which makes "now" out of hours and tomorrow noon inside business hours.
NIGHT = datetime.now(timezone.utc).replace(microsecond=0)
DAY = (NIGHT + timedelta(days=1)).replace(hour=12, minute=0, second=0)
BLUEPRINT = [{"type": "streaming", "mode": "managed", "settings": {"topic": "orders"}}]
NIGHT_SHIFT = {"enabled": True, "timezone": "UTC", "business_start": "00:00", "business_end": "23:59:59",
               "business_days": [DAY.weekday()]}


class Clock:
    def __init__(self, now: datetime = NIGHT) -> None:
        self.value = now

    def now(self) -> datetime:
        return self.value


class LagGateway:
    """Observability gateway fake (external system): consumer lag evidence for any resource."""

    def metrics(self, ctx, query):
        doc = {"metric": "kafka.consumer.lag", "value": 9000, "dpe.component": "kafka",
               "@timestamp": "2030-01-01T02:59:00Z"}
        return SimpleNamespace(data=SimpleNamespace(points=[doc]))


class FakeExecutor:
    """Records each call by tenant: on a shared PostgreSQL database other tests' tenants can have jobs too."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.by_tenant: dict[str, list[dict[str, Any]]] = {}

    def for_tenant(self, tenant_id: str) -> list[dict[str, Any]]:
        return self.by_tenant.get(tenant_id, [])

    def execute(self, ctx, run, runbook):
        from dpe_worker.models import JobResult
        self.calls.append(runbook)
        self.by_tenant.setdefault(ctx.tenant_id, []).append(runbook)
        return JobResult(True, outputs={"executed": runbook["action"]}, message="done")


class FakeInner:
    def __init__(self) -> None:
        self.calls = 0

    def run(self, job, ctx, secrets):
        self.calls += 1
        raise AssertionError("a runbook run must never reach the terraform runner")


class NightWorld:
    """One tenant. ``sender`` records the notifications of its channel (events incident.opened)."""

    def __init__(self, repo: Any, *, settings: dict[str, Any] | None = None, suspended: bool = False,
                 allow_standing: bool = True, oncall: bool = True, channel: bool = True,
                 incidents: int = 1, resource: bool = True) -> None:
        self.repo = repo
        tenant = repo.platform.tenants.create(f"t-{uuid.uuid4().hex[:8]}",
                                              {"night_shift": NIGHT_SHIFT} if settings is None else settings)
        self.tenant_id = tenant.id
        self.ctx = TenantContext(tenant.id, "admin-1", Role.admin, TenantStatus.active)
        t = self.t = repo.for_tenant(self.ctx)
        project = t.projects.create("orders")
        self.environment = t.environments.create(project.id, "dev")
        t.blueprints.create_version(project.id, self.environment.id, BLUEPRINT)
        if allow_standing:
            t.governance_profiles.set(self.environment.id, allow_standing_approvals=True)
        self.resource = (t.platform_resources.register("kafka", "aws", "kafka-ext-1", "orders-kafka",
                                                       self.environment.id) if resource else None)
        self.incidents = [t.incidents.create("high", f"Consumer lag high {i}",
                                             self.resource.id if self.resource else None) for i in range(incidents)]
        self.sre = RepositorySre(repo).for_tenant(self.ctx)
        if oncall:
            self.sre.oncall_schedules.create(OnCallSchedule(
                id="s1", rotation=[OnCallShift(user_id="ann", start=NIGHT - timedelta(hours=3),
                                               end=NIGHT + timedelta(hours=6))], escalation=["lead"]))
        self.backend = SecretBackendFake()
        self.sender = FakeSender()
        if channel:
            name = f"dpe/tenants/{tenant.id}/hook"
            self.backend.add(name)
            t.notification_channels.create("webhook", "oncall", SecretRef(backend=BACKEND, name=name,
                                                                          scope=tenant.id), None, ["incident.opened"])
        if suspended:
            repo.platform.tenants.set_status(tenant.id, TenantStatus.suspended)

    def grant(self, max_uses: int = 1, **changes: Any) -> StandingApproval:
        base: dict[str, Any] = dict(
            scope=StandingScope(environment_ids=[self.environment.id], resource_types=["kafka"],
                                runbook_ids=["lag-high"]),
            expires_at=NIGHT + timedelta(days=1), max_uses=max_uses)
        base.update(changes)
        return self.sre.standing_approvals.create(StandingApproval(**base))

    def actions(self, resource_id: str | None = None) -> list[str]:
        return [e.action for e in self.t.audit.list(resource_id=resource_id)]

    def jobs(self, queue: Any) -> list[Any]:
        runs = [r for r in self.t.runs.list() if r.outputs.get("runbook")]
        return [j for j in (queue.get_for_run(self.tenant_id, r.id) for r in runs) if j is not None]


def make_tasks(repo: Any, queue: Any, clock: Clock, world: NightWorld, **kwargs: Any):
    """``build_scheduled_tasks`` with Night_Shift on a fake gateway. One resolver and sender per world."""
    resolver = SecretResolver({BACKEND: world.backend})
    notifications = NotificationService(repo, resolver, Redactor(), world.sender)
    nightshift = build_nightshift(repo, queue, notifications, {}, gateway=kwargs.pop("gateway", LagGateway()))
    return build_scheduled_tasks(repo, resolver, sender=world.sender, clock=clock.now, nightshift=nightshift,
                                 queue=queue, **kwargs)
