from __future__ import annotations
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any
import pytest
from repo_world import world  # noqa: F401  (memory and PostgreSQL)
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_api.incidents.alert_signal import get_alert_source
from dpe_api.obs_dependencies import get_clock, get_obs_gateway
from dpe_api.routes_observability import get_license_status, get_version_status
from dpe_api.sre_dependencies import get_sre_manager
from dpe_obs.alerts import KibanaAlert
from dpe_obs.gateway import ElasticsearchGateway
from dpe_obs.license import LicenseStatus
from dpe_obs.models import GatewayResult, TENANT_FIELD
from dpe_obs.sre.alert_zero import AlertCorrelator
from dpe_obs.sre.management import SreManager
from dpe_obs.sre.persistent import RepositorySre
from dpe_obs.sre.models import Alert, HandoverContent, HandoverReport
from dpe_obs.version import evaluate_versions
from dpe_store.models import EnvironmentType
NOW = datetime(2025, 3, 10, 12, 0, tzinfo=timezone.utc)
OK = evaluate_versions("9.6.1", "9.6.1")
TRIAL = LicenseStatus(type="trial", status="active")
BASIC = LicenseStatus(type="basic", status="active")
class FakeKibana:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []
    def put_alert_rule(self, space_id, rule_id, body):
        self.calls.append(("rule", space_id, rule_id))
        return {"ok": True}
    def put_ml_job(self, space_id, job_id, body):
        self.calls.append(("ml", space_id, job_id))
        return {"ok": True}
    def put_slo(self, space_id, slo_id, body):
        self.calls.append(("slo", space_id, slo_id))
        return {"ok": True}
    def delete_alert_rule(self, space_id, rule_id):
        self.calls.append(("rule-delete", space_id, rule_id))
        return {"ok": True}
    def delete_ml_job(self, space_id, job_id):
        self.calls.append(("ml-delete", space_id, job_id))
        return {"ok": True}
    def delete_slo(self, space_id, slo_id):
        self.calls.append(("slo-delete", space_id, slo_id))
        return {"ok": True}
    def create_case(self, space_id, body):
        return {"ok": True}
class FakeSearch:
    def __init__(self, hits: list[dict[str, Any]] | None = None) -> None:
        self.hits = hits or []
    def search(self, *, index: str, body: dict[str, Any], request_timeout: float) -> dict[str, Any]:
        return {"hits": {"hits": [{"_source": h} for h in self.hits]}}
class FakeAlerts:
    def __init__(self, result: GatewayResult[Any]) -> None:
        self.result = result
    def alerts(self, ctx, rule_id, since):
        return self.result
class Env:
    def __init__(self, world, hits=None, license=TRIAL, versions=OK) -> None:
        self.world, self.kibana = world, FakeKibana()
        app = world.client.app
        self.sre = RepositorySre(world.repo)
        app.dependency_overrides[get_version_status] = lambda: versions
        app.dependency_overrides[get_license_status] = lambda: license
        app.dependency_overrides[get_clock] = lambda: (lambda: NOW)
        gateway = ElasticsearchGateway(FakeSearch(hits), lambda: versions, clock=lambda: NOW)
        app.dependency_overrides[get_obs_gateway] = lambda: gateway
        manager = SreManager(self.kibana, lambda: versions)
        app.dependency_overrides[get_sre_manager] = lambda: manager
        self.alerts(GatewayResult(data=None, observability_status="degraded"))
    def alerts(self, result: GatewayResult[Any]) -> None:
        self.world.client.app.dependency_overrides[get_alert_source] = lambda: FakeAlerts(result)
    def ctx(self, tenant: str = "a", role: Role = Role.admin) -> TenantContext:
        return TenantContext(self.world.tenant_ids[tenant], f"{tenant}-{role.value}", role)
    def environment(self, tenant: str = "a", allow: bool = True, kind=EnvironmentType.development) -> str:
        repo = self.world.repo.for_tenant(self.ctx(tenant))
        env = repo.environments.create(repo.projects.create("p").id, "e", kind)
        repo.governance_profiles.set(env.id, allow_standing_approvals=allow)
        return env.id
def call(world, method: str, path: str, tenant: str = "a", role: str = "admin", json: Any = None):
    return world.client.request(method, path, headers=world.headers(tenant, role), json=json)
SLO = {"id": "orders-avail", "resource_id": "r1", "target": 0.99, "window": "30d", "indicator": "availability"}
RULE = {"id": "cpu-high", "name": "CPU high", "metric": "cpu", "threshold": 90.0}
JOB = {"id": "cpu-anomaly", "metric": "cpu"}
SCHEDULE = {"id": "primary", "rotation": [], "escalation": ["u1"], "business_hours": {}}
def approval_body(env_id: str, **extra: Any) -> dict[str, Any]:
    return {"scope": {"environment_ids": [env_id], "resource_types": ["kafka"], "runbook_ids": ["restart"]},
            "risk_ceiling": "low", "expires_at": (NOW + timedelta(days=1)).isoformat(), "max_uses": 3, **extra}
CONFIG_ROUTES = [("/v1/slos", SLO, "slo"), ("/v1/alert-rules", RULE, "rule"), ("/v1/anomaly-jobs", JOB, "ml")]
# -- contract surface ----------------------------------------------------------------------------------------------
def test_all_ten_sre_operations_are_served(world) -> None:
    paths = world.client.app.openapi()["paths"]
    served = {(m.upper(), p) for p, item in paths.items() for m in item}
    expected = {("GET", "/v1/slos"), ("PUT", "/v1/slos"), ("GET", "/v1/alert-rules"), ("PUT", "/v1/alert-rules"),
                ("GET", "/v1/anomaly-jobs"), ("PUT", "/v1/anomaly-jobs"), ("GET", "/v1/alerts/zero-metrics"),
                ("PUT", "/v1/oncall/schedules"), ("POST", "/v1/standing-approvals"),
                ("GET", "/v1/nightshift/handovers")}
    assert expected <= served
# -- config lists: slos, alert rules, anomaly jobs -----------------------------------------------------------------
@pytest.mark.parametrize("path,item,kind", CONFIG_ROUTES)
def test_put_applies_through_the_manager_stores_and_audits(world, path, item, kind) -> None:
    env = Env(world)
    resp = call(world, "PUT", path, json=[item])
    assert resp.status_code == 200, resp.text
    assert [r["id"] for r in resp.json()] == [item["id"]]
    tenant = world.tenant_ids["a"]
    name, space, ident = env.kibana.calls[0]
    assert (name, space) == (kind, f"dpe-{tenant}")
    if kind == "slo":  # a tenant UUID plus the id exceeds the 36 characters Kibana accepts for an SLO id
        assert ident == SreManager._kibana_slo_id(f"{tenant}-{item['id']}") and 8 <= len(ident) <= 36
    else:
        assert ident == f"{tenant}-{item['id']}"
    assert [r["id"] for r in call(world, "GET", path, role="viewer").json()] == [item["id"]]
    audit = world.repo.for_tenant(env.ctx()).audit.list()
    assert any(e.action.endswith(".updated") for e in audit)
@pytest.mark.parametrize("path,item,kind", CONFIG_ROUTES)
def test_other_tenants_cannot_see_or_overwrite_the_list(world, path, item, kind) -> None:
    Env(world)
    assert call(world, "PUT", path, json=[item]).status_code == 200
    assert call(world, "GET", path, tenant="b", role="viewer").json() == []
    assert call(world, "PUT", path, tenant="b", json=[{**item, "id": "other"}]).status_code == 200
    assert [r["id"] for r in call(world, "GET", path, role="viewer").json()] == [item["id"]]
    assert [r["id"] for r in call(world, "GET", path, tenant="b", role="viewer").json()] == ["other"]
@pytest.mark.parametrize("path,item,kind", CONFIG_ROUTES)
def test_body_tenant_id_mismatch_is_403_and_nothing_is_applied(world, path, item, kind) -> None:
    env = Env(world)
    resp = call(world, "PUT", path, json=[{**item, "tenant_id": world.tenant_ids["b"]}])
    assert resp.status_code == 403 and resp.json() == {"detail": "tenant_mismatch"}
    assert env.kibana.calls == []
    assert call(world, "PUT", path, json=[{**item, "tenant_id": world.tenant_ids["a"]}]).status_code == 200
    assert call(world, "PUT", f"{path}?tenant_id={world.tenant_ids['b']}", json=[item]).status_code == 403
@pytest.mark.parametrize("path,item,kind", CONFIG_ROUTES)
def test_suspended_tenant_cannot_write(world, path, item, kind) -> None:
    env = Env(world)
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], TenantStatus.suspended)
    resp = call(world, "PUT", path, json=[item])
    assert resp.status_code == 403 and resp.json() == {"detail": "tenant_suspended"}
    assert env.kibana.calls == [] and call(world, "GET", path, role="viewer").status_code == 200
@pytest.mark.parametrize("path,item,kind", CONFIG_ROUTES)
@pytest.mark.parametrize("role", ["viewer", "builder", "approver"])
def test_only_admins_can_put(world, path, item, kind, role) -> None:
    Env(world)
    assert call(world, "PUT", path, role=role, json=[item]).status_code == 403
    assert call(world, "GET", path, role=role).status_code == 200
@pytest.mark.parametrize("path,item,kind", CONFIG_ROUTES)
def test_duplicate_ids_are_409_and_bad_input_is_422(world, path, item, kind) -> None:
    env = Env(world)
    assert call(world, "PUT", path, json=[item, item]).status_code == 409
    assert call(world, "PUT", path, json=[{**item, "id": "Bad Id!"}]).status_code == 422
    assert call(world, "PUT", path, json=[{"id": "x"}]).status_code == 422
    assert env.kibana.calls == []
@pytest.mark.parametrize("path,item,kind", CONFIG_ROUTES)
def test_unlicensed_backend_is_409_capability_unavailable_with_reason(world, path, item, kind) -> None:
    env = Env(world, license=BASIC)
    resp = call(world, "PUT", path, json=[item])
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "capability_unavailable"
    assert resp.json()["detail"]["reason"] == "license_basic"
    assert env.kibana.calls == []
def test_kibana_failure_keeps_the_record_marked_sync_failed(world) -> None:
    env = Env(world)
    env.kibana.put_alert_rule = lambda *a: (_ for _ in ()).throw(RuntimeError("down api_key=abc123SECRET"))
    resp = call(world, "PUT", "/v1/alert-rules", json=[RULE])
    assert resp.status_code == 200
    [item] = resp.json()
    assert item["id"] == RULE["id"] and item["sync_state"] == "sync_failed"
    assert item["sync_error"] == "observability_unavailable" and "abc123SECRET" not in resp.text
    assert [r["sync_state"] for r in call(world, "GET", "/v1/alert-rules").json()] == ["sync_failed"]
# -- SLO reading ---------------------------------------------------------------------------------------------------
def slo_doc(world, good: int, total: int, tenant: str = "a") -> dict[str, Any]:
    return {TENANT_FIELD: world.tenant_ids[tenant], "@timestamp": "2025-03-10T11:00:00+00:00",
            "slo.id": SLO["id"], "slo.good": good, "slo.total": total}
def test_slo_with_data_reports_attainment_and_budget(world) -> None:
    Env(world, hits=[slo_doc(world, 99, 100)])
    assert call(world, "PUT", "/v1/slos", json=[SLO]).status_code == 200
    [slo] = call(world, "GET", "/v1/slos", role="viewer").json()
    assert slo["status"] == "ok" and slo["attainment"] == 0.99 and slo["burn_rate"] == pytest.approx(1.0)
    assert slo["exhausted"] is True
def test_slo_without_data_is_no_data_not_zero_or_ok(world) -> None:
    Env(world, hits=[])
    call(world, "PUT", "/v1/slos", json=[SLO])
    [slo] = call(world, "GET", "/v1/slos", role="viewer").json()
    assert slo["status"] == "no_data"
    assert "attainment" not in slo and "burn_rate" not in slo and "error_budget_remaining" not in slo
def test_slo_read_ignores_documents_of_another_tenant(world) -> None:
    Env(world, hits=[slo_doc(world, 100, 100, tenant="b")])
    call(world, "PUT", "/v1/slos", json=[SLO])
    assert call(world, "GET", "/v1/slos", role="viewer").json()[0]["status"] == "no_data"
def test_slo_read_is_409_when_the_capability_is_off(world) -> None:
    Env(world, license=BASIC)
    resp = call(world, "GET", "/v1/slos", role="viewer")
    assert resp.status_code == 409 and resp.json()["detail"]["capability"] == "slo"
# -- Alert_Zero ----------------------------------------------------------------------------------------------------
def kibana_alert(uuid: str, rule: str = "t-r1", resource: str | None = "res1") -> KibanaAlert:
    return KibanaAlert(uuid=uuid, rule_id=rule, status="active", title="CPU high", resource_id=resource)
def test_zero_metrics_groups_duplicate_alerts(world) -> None:
    env = Env(world)
    env.alerts(GatewayResult(data=[kibana_alert("1"), kibana_alert("2"), kibana_alert("3", "t-r2")],
                             observability_status="ok"))
    body = call(world, "GET", "/v1/alerts/zero-metrics", role="viewer").json()
    assert body["status"] == "ok" and body["volume"] == 3 and body["suppressed_count"] == 0
    assert body["deduplication_ratio"] == pytest.approx(1 / 3) and body["actionable_backlog"] == 2
    assert world.repo.for_tenant(env.ctx()).incidents.list() == []  # a read opens no incident
def test_zero_metrics_is_no_data_when_degraded_or_empty(world) -> None:
    env = Env(world)
    assert call(world, "GET", "/v1/alerts/zero-metrics", role="viewer").json() == {
        "status": "no_data", "observability_status": "degraded"}
    env.alerts(GatewayResult(data=[], observability_status="ok"))
    assert call(world, "GET", "/v1/alerts/zero-metrics", role="viewer").json() == {
        "status": "no_data", "observability_status": "ok"}
def test_zero_metrics_rejects_foreign_tenant_id_and_bad_range(world) -> None:
    Env(world)
    path = "/v1/alerts/zero-metrics"
    assert call(world, "GET", f"{path}?tenant_id={world.tenant_ids['b']}", role="viewer").status_code == 403
    assert call(world, "GET", f"{path}?from=2025-03-10T10:00:00Z&to=2025-03-10T09:00:00Z",
                role="viewer").status_code == 422
    assert world.client.get(path).status_code == 401
# -- on-call schedules ---------------------------------------------------------------------------------------------
def test_oncall_put_stores_per_tenant_and_replaces(world) -> None:
    env = Env(world)
    resp = call(world, "PUT", "/v1/oncall/schedules", json=[SCHEDULE])
    assert resp.status_code == 200 and resp.json()[0]["tenant_id"] == world.tenant_ids["a"]
    assert [s.id for s in env.sre.for_tenant(env.ctx("a")).oncall_schedules.list()] == ["primary"]
    assert env.sre.for_tenant(env.ctx("b")).oncall_schedules.list() == []
    call(world, "PUT", "/v1/oncall/schedules", tenant="b", json=[{**SCHEDULE, "id": "b-only"}])
    call(world, "PUT", "/v1/oncall/schedules", json=[{**SCHEDULE, "id": "second"}])
    assert [s.id for s in env.sre.for_tenant(env.ctx("a")).oncall_schedules.list()] == ["second"]
    assert [s.id for s in env.sre.for_tenant(env.ctx("b")).oncall_schedules.list()] == ["b-only"]
def test_oncall_cannot_take_over_another_tenants_schedule_id(world) -> None:
    env = Env(world)
    call(world, "PUT", "/v1/oncall/schedules", json=[SCHEDULE])
    call(world, "PUT", "/v1/oncall/schedules", tenant="b", json=[{**SCHEDULE, "escalation": ["intruder"]}])
    [mine] = env.sre.for_tenant(env.ctx("a")).oncall_schedules.list()
    assert mine.escalation == ["u1"]
def test_oncall_tenant_mismatch_suspended_and_roles(world) -> None:
    env = Env(world)
    path = "/v1/oncall/schedules"
    assert call(world, "PUT", path, json=[{**SCHEDULE, "tenant_id": world.tenant_ids["b"]}]).status_code == 403
    for role in ("viewer", "builder", "approver"):
        assert call(world, "PUT", path, role=role, json=[SCHEDULE]).status_code == 403
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], TenantStatus.suspended)
    assert call(world, "PUT", path, json=[SCHEDULE]).json() == {"detail": "tenant_suspended"}
    assert env.sre.for_tenant(env.ctx("a")).oncall_schedules.list() == []
# -- standing approvals --------------------------------------------------------------------------------------------
def test_standing_approval_is_created_audited_and_returns_201(world) -> None:
    env = Env(world)
    env_id = env.environment()
    resp = call(world, "POST", "/v1/standing-approvals", role="approver", json=approval_body(env_id))
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["created_by"] == "a-approver" and body["max_uses"] == 3 and body["id"]
    assert [a.id for a in env.sre.for_tenant(env.ctx()).standing_approvals.list()] == [body["id"]]
    assert env.sre.for_tenant(env.ctx("b")).standing_approvals.list() == []
    audit = world.repo.for_tenant(env.ctx()).audit.list()
    assert any(e.action == "standing_approval.created" for e in audit)
def test_standing_approval_is_409_when_the_profile_prohibits_it(world) -> None:
    env = Env(world)
    denied = env.environment(allow=False)
    production = env.environment(allow=True, kind=EnvironmentType.production)
    for env_id in (denied, production, "does-not-exist"):
        resp = call(world, "POST", "/v1/standing-approvals", json=approval_body(env_id))
        assert resp.status_code == 409 and resp.json()["detail"]["code"] == "standing_approval_prohibited"
    assert env.sre.for_tenant(env.ctx()).standing_approvals.list() == []
def test_standing_approval_for_another_tenants_environment_looks_like_a_missing_one(world) -> None:
    env = Env(world)
    foreign = env.environment("b")
    resp = call(world, "POST", "/v1/standing-approvals", json=approval_body(foreign))
    missing = call(world, "POST", "/v1/standing-approvals", json=approval_body("does-not-exist"))
    assert resp.status_code == missing.status_code == 409 and resp.json() == missing.json()
@pytest.mark.parametrize("role", ["viewer", "builder"])
def test_standing_approval_needs_approve_permission(world, role) -> None:
    env = Env(world)
    assert call(world, "POST", "/v1/standing-approvals", role=role,
                json=approval_body(env.environment())).status_code == 403
def test_standing_approval_tenant_mismatch_suspended_and_invalid(world) -> None:
    env = Env(world)
    env_id = env.environment()
    path = "/v1/standing-approvals"
    assert call(world, "POST", path, json=approval_body(env_id, tenant_id=world.tenant_ids["b"])).status_code == 403
    assert call(world, "POST", path, json=approval_body(env_id, max_uses=0)).status_code == 422
    assert call(world, "POST", path, json=approval_body(env_id, risk_ceiling="high")).status_code == 422
    assert call(world, "POST", path, json={"scope": {}}).status_code == 422
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], TenantStatus.suspended)
    assert call(world, "POST", path, json=approval_body(env_id)).json() == {"detail": "tenant_suspended"}
# -- handovers -----------------------------------------------------------------------------------------------------
def test_handovers_list_only_the_tenants_reports(world) -> None:
    env = Env(world)
    for tenant in ("a", "b"):
        env.sre.for_tenant(env.ctx(tenant)).handover_reports.create(HandoverReport(
            id=f"{tenant}-report", period_start=NOW - timedelta(hours=8), period_end=NOW,
            content=HandoverContent(incidents_handled=[f"{tenant}-incident"])))
    reports = call(world, "GET", "/v1/nightshift/handovers", role="viewer").json()
    assert [r["id"] for r in reports] == ["a-report"]
    assert reports[0]["tenant_id"] == world.tenant_ids["a"]
    assert call(world, "GET", f"/v1/nightshift/handovers?tenant_id={world.tenant_ids['b']}",
                role="viewer").status_code == 403
    world.add_tenant("c")
    assert call(world, "GET", "/v1/nightshift/handovers", tenant="c", role="viewer").json() == []
# -- API and worker share the records ------------------------------------------------------------------------------
class _Analyzer:
    def run(self, agent_type, task_input, ctx):
        class Task:
            output = {"causes": [{"kind": "throughput", "description": "consumer lag"}]}
        return Task()
class _Queue:
    def __init__(self) -> None:
        self.jobs: list[Any] = []
    def enqueue_runbook(self, ctx, job):
        self.jobs.append(job)
        return f"job-{len(self.jobs)}"
class _Quiet:
    def notify(self, ctx, user_id, subject, body) -> None:
        return None
class _NoMetrics:
    def metrics(self, ctx, query):
        return GatewayResult(data=None, observability_status="ok")
class _Locator:
    def __init__(self, environment_id: str) -> None:
        self.environment_id = environment_id
    def locate(self, ctx, resource_id):
        from dpe_obs.sre.models import ResourceInfo
        return ResourceInfo(environment_id=self.environment_id, resource_type="kafka")
def _worker_repository(world):
    """A second repository instance on the same database, as a separate worker process would open it. The
    in-memory store cannot be opened twice, so there it is the same instance."""
    url = os.environ.get("DPE_TEST_DATABASE_URL")
    if type(world.repo).__name__ != "PostgresRepository":
        return world.repo, lambda: None
    from dpe_store.postgres import PostgresRepository
    other = PostgresRepository(url)
    return other, other.dispose
def _night_scheduler(repository, ctx, environment_id, queue):
    from dpe_api.sre_dependencies import RepositoryProfileLookup
    from dpe_obs.sre.nightshift import NightShiftConfig, NightShiftScheduler
    from dpe_obs.sre.runbooks import RunbookCatalog
    view = repository.for_tenant(ctx)
    return NightShiftScheduler(
        ctx=ctx, config=NightShiftConfig(enabled=True), analyzer=_Analyzer(), incidents=view.incidents,
        gateway=_NoMetrics(), runbooks=RunbookCatalog(), profiles=RepositoryProfileLookup(repository),
        locator=_Locator(environment_id), worker_queue=queue, notifier=_Quiet(), audit=view.audit,
        repo=RepositorySre(repository).for_tenant(ctx))
def test_worker_instance_sees_the_api_standing_approval_and_each_use_is_spent_once(world) -> None:
    env = Env(world)
    env_id = env.environment()
    body = {**approval_body(env_id), "scope": {"environment_ids": [env_id], "resource_types": ["kafka"],
                                               "runbook_ids": ["lag-high"]}, "max_uses": 1}
    created = call(world, "POST", "/v1/standing-approvals", role="approver", json=body)
    assert created.status_code == 201, created.text
    worker_repo, close = _worker_repository(world)
    try:
        ctx = TenantContext(world.tenant_ids["a"], "night-worker", Role.admin, TenantStatus.active)
        incidents = [worker_repo.for_tenant(ctx).incidents.create("high", f"lag {n}", "kafka-1") for n in range(2)]
        assert [a.id for a in RepositorySre(worker_repo).for_tenant(ctx).standing_approvals.list()] == [created.json()["id"]]
        queue, night = _Queue(), NOW + timedelta(hours=15)  # Tuesday 03:00 UTC, before the approval expires
        schedulers = [_night_scheduler(worker_repo, ctx, env_id, queue) for _ in incidents]
        gate = threading.Barrier(len(schedulers))
        def tick(scheduler):
            gate.wait()
            scheduler.tick(night)
        threads = [threading.Thread(target=tick, args=(s,)) for s in schedulers]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert len(queue.jobs) == 1 and queue.jobs[0].standing_approval_id == created.json()["id"]
        assert queue.jobs[0].tenant_id == world.tenant_ids["a"]
        escalated = [e for e in worker_repo.for_tenant(ctx).audit.list() if e.action == "nightshift.escalated"]
        # which reason the loser sees depends on whether it read the approval before or after the winner's update
        assert [e.metadata["reason"] for e in escalated] in (["standing_approval_exhausted"],
                                                              ["no_covering_standing_approval"])
        spent = RepositorySre(world.repo).for_tenant(ctx).standing_approvals.get(created.json()["id"])
        assert spent.uses == 1  # the API process reads what the worker wrote
    finally:
        close()
def test_runbooks_triage_and_handovers_written_by_the_worker_are_read_by_the_api(world) -> None:
    env = Env(world)
    env_id = env.environment()
    worker_repo, close = _worker_repository(world)
    try:
        ctx = TenantContext(world.tenant_ids["a"], "night-worker", Role.admin, TenantStatus.active)
        call(world, "PUT", "/v1/oncall/schedules", json=[SCHEDULE])
        scheduler = _night_scheduler(worker_repo, ctx, env_id, _Queue())
        worker_repo.for_tenant(ctx).incidents.create("high", "lag", "kafka-1")
        night = NOW + timedelta(hours=15)
        assert scheduler.tick(night).triaged
        assert scheduler.tick(night + timedelta(hours=9)).handover is not None  # business hours: handover is built
        reports = call(world, "GET", "/v1/nightshift/handovers", role="viewer").json()
        assert len(reports) == 1 and reports[0]["tenant_id"] == world.tenant_ids["a"]
        assert call(world, "GET", "/v1/nightshift/handovers", tenant="b", role="viewer").json() == []
    finally:
        close()
def test_alert_groups_and_counters_persist_across_correlators(world) -> None:
    env = Env(world)
    ctx = env.ctx()
    worker_repo, close = _worker_repository(world)
    try:
        def correlator(repository):
            view = repository.for_tenant(ctx)
            return AlertCorrelator(ctx, view.incidents, _NoWindowsSource(), view.audit, store=view.sre)
        def alert(minutes, resource="res"):
            return Alert(tenant_id=ctx.tenant_id, rule_id="r", resource_id=resource, severity="high",
                         observed_at=NOW + timedelta(minutes=minutes))
        correlator(world.repo).ingest([alert(0), alert(1)])
        second = correlator(worker_repo)  # another process: loads the stored group and counters
        second.ingest([alert(2), alert(300, "res-2")])
        metrics = second.metrics()
        assert (metrics.volume, metrics.suppressed_count) == (4, 0)
        assert sorted(g.count for g in second.groups) == [1, 3]
        assert correlator(world.repo).metrics().volume == 4
        other = world.repo.for_tenant(env.ctx("b")).sre
        assert other.state_get().alert_volume == 0 and other.record_list("alert_group") == []
    finally:
        close()
class _NoWindowsSource:
    def approved_windows(self, ctx):
        return []
