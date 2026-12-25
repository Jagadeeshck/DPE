"""Desired-state sync of SLOs, alert rules and anomaly jobs (``SreSync``), over the in-memory repository."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
import pytest
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_obs.sre.management import AlertRuleSpec, AnomalyJobSpec, SreManager
from dpe_obs.sre.models import Slo
from dpe_obs.sre.sync import SreSync
from dpe_obs.version import evaluate_versions
from dpe_store import InMemoryRepository
OK = evaluate_versions("9.6.1", "9.6.1")
class Kibana:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.down = False
    def _do(self, name: str, ident: str) -> dict:
        if self.down:
            raise RuntimeError("kibana down api_key=abc123SECRET")
        self.calls.append((name, ident))
        return {}
    def put_alert_rule(self, space, rule_id, body): return self._do("put_rule", rule_id)
    def put_ml_job(self, space, job_id, body): return self._do("put_job", job_id)
    def put_slo(self, space, slo_id, body): return self._do("put_slo", slo_id)
    def delete_alert_rule(self, space, rule_id): return self._do("del_rule", rule_id)
    def delete_ml_job(self, space, job_id): return self._do("del_job", job_id)
    def delete_slo(self, space, slo_id): return self._do("del_slo", slo_id)
    def create_case(self, space, body): return {}
@pytest.fixture
def rig():
    repo = InMemoryRepository()
    tenant = repo.platform.tenants.create("acme")
    ctx = TenantContext(tenant.id, "admin", Role.admin, TenantStatus.active)
    base = datetime.now(timezone.utc)  # records are stamped with the store's wall clock
    kibana, clock = Kibana(), [base]
    sync = SreSync(SreManager(kibana, lambda: OK), lambda c: repo.for_tenant(c).sre, clock=lambda: clock[0])
    class Rig:
        pass
    r = Rig()
    r.repo, r.ctx, r.kibana, r.sync, r.clock, r.base = repo, ctx, kibana, sync, clock, base
    r.store = repo.for_tenant(ctx).sre
    r.prefix = f"{tenant.id}-"
    return r
def rule(i: str, threshold: float = 90.0) -> AlertRuleSpec:
    return AlertRuleSpec(id=i, name=i, metric="cpu", threshold=threshold)
def states(rig, kind="alert_rule") -> dict[str, str]:
    return {r.item_id: r.sync_state for r in rig.store.config_list(kind)}
def test_new_items_are_created_and_marked_synced(rig):
    results = rig.sync.reconcile(rig.ctx, "alert_rule", [rule("a"), rule("b")])
    assert [(r.item_id, r.action, r.status) for r in results] == [("a", "create", "synced"), ("b", "create", "synced")]
    assert states(rig) == {"a": "synced", "b": "synced"}
    assert [c[0] for c in rig.kibana.calls] == ["put_rule", "put_rule"]
def test_an_unchanged_list_makes_no_kibana_call(rig):
    rig.sync.reconcile(rig.ctx, "alert_rule", [rule("a")])
    rig.kibana.calls.clear()
    results = rig.sync.reconcile(rig.ctx, "alert_rule", [rule("a")])
    assert [(r.action, r.status) for r in results] == [("unchanged", "unchanged")] and rig.kibana.calls == []
def test_creates_then_updates_then_deletes_in_that_order(rig):
    rig.sync.reconcile(rig.ctx, "alert_rule", [rule("keep"), rule("change"), rule("drop")])
    rig.kibana.calls.clear()
    results = rig.sync.reconcile(rig.ctx, "alert_rule", [rule("new"), rule("keep"), rule("change", 50.0)])
    assert [(r.item_id, r.action) for r in results if r.action != "unchanged"] == [
        ("new", "create"), ("change", "update"), ("drop", "delete")]
    assert rig.kibana.calls == [("put_rule", rig.prefix + "new"), ("put_rule", rig.prefix + "change"),
                                ("del_rule", rig.prefix + "drop")]
    assert states(rig) == {"keep": "synced", "change": "synced", "new": "synced"}  # the deleted item is gone
    assert rig.store.config_get("alert_rule", "change").body["threshold"] == 50.0
def test_a_kibana_failure_keeps_the_record_marked_sync_failed_without_leaking_the_error(rig):
    rig.kibana.down = True
    [result] = rig.sync.reconcile(rig.ctx, "alert_rule", [rule("a")])
    assert (result.status, result.error) == ("sync_failed", "observability_unavailable")
    record = rig.store.config_get("alert_rule", "a")
    assert record.sync_state == "sync_failed" and record.sync_error == "observability_unavailable"
    assert "abc123SECRET" not in repr(record)
    rig.kibana.down = False
    [again] = rig.sync.reconcile(rig.ctx, "alert_rule", [rule("a")])  # the same list retries the failed item
    assert (again.action, again.status) == ("update", "synced") and states(rig) == {"a": "synced"}
def test_a_failed_delete_keeps_the_record_until_kibana_deletes_it(rig):
    rig.sync.reconcile(rig.ctx, "alert_rule", [rule("a")])
    rig.kibana.down = True
    [result] = rig.sync.reconcile(rig.ctx, "alert_rule", [])
    assert (result.action, result.status) == ("delete", "sync_failed")
    record = rig.store.config_get("alert_rule", "a")
    assert record.pending_delete and record.sync_state == "sync_failed"
    rig.kibana.down = False
    rig.clock[0] = rig.base + timedelta(minutes=20)
    assert [(r.action, r.status) for r in rig.sync.retry(rig.ctx)] == [("retry", "synced")]
    assert rig.store.config_list("alert_rule") == [] and rig.kibana.calls[-1] == ("del_rule", rig.prefix + "a")
def test_worker_retry_honours_the_backoff_and_reapplies_failed_items(rig):
    rig.kibana.down = True
    rig.sync.reconcile(rig.ctx, "alert_rule", [rule("a")])
    rig.kibana.down = False
    rig.clock[0] = rig.base + timedelta(seconds=10)
    assert rig.sync.retry(rig.ctx) == []  # too early: the first backoff is 30 seconds
    rig.clock[0] = rig.base + timedelta(minutes=2)
    [result] = rig.sync.retry(rig.ctx)
    assert (result.status, states(rig)) == ("synced", {"a": "synced"})
    assert rig.sync.retry(rig.ctx) == []  # synced items are left alone
def test_a_crashed_request_leaves_a_pending_item_that_the_worker_applies_later(rig):
    rig.store.config_put("anomaly_job", "lag", AnomalyJobSpec(id="lag", metric="cpu").model_dump(mode="json"))
    rig.clock[0] = rig.base + timedelta(seconds=5)
    assert rig.sync.retry(rig.ctx) == []
    rig.clock[0] = rig.base + timedelta(minutes=2)
    [result] = rig.sync.retry(rig.ctx)
    assert result.status == "synced" and rig.kibana.calls == [("put_job", rig.prefix + "lag")]
def test_slos_and_jobs_use_their_own_kibana_calls(rig):
    slo = Slo(id="orders", resource_id="r1", target=0.99, window="30d", indicator="availability")
    rig.sync.reconcile(rig.ctx, "slo", [slo])
    rig.sync.reconcile(rig.ctx, "anomaly_job", [AnomalyJobSpec(id="lag", metric="cpu")])
    rig.sync.reconcile(rig.ctx, "slo", [])
    rig.sync.reconcile(rig.ctx, "anomaly_job", [])
    names = [c[0] for c in rig.kibana.calls]
    assert names == ["put_slo", "put_rule", "put_job", "del_rule", "del_slo", "del_job"]
    assert rig.store.config_list("slo") == [] and rig.store.config_list("anomaly_job") == []
def test_a_failure_of_one_item_does_not_stop_the_others(rig):
    original = rig.kibana.put_alert_rule
    def flaky(space, rule_id, body):
        if rule_id.endswith("-bad"):
            raise RuntimeError("boom")
        return original(space, rule_id, body)
    rig.kibana.put_alert_rule = flaky
    results = rig.sync.reconcile(rig.ctx, "alert_rule", [rule("bad"), rule("good")])
    assert {r.item_id: r.status for r in results} == {"bad": "sync_failed", "good": "synced"}
def test_unsupported_version_is_a_sync_failure_with_its_own_reason(rig):
    old = evaluate_versions("9.5.0", "9.5.0")
    sync = SreSync(SreManager(rig.kibana, lambda: old), lambda c: rig.repo.for_tenant(c).sre)
    [result] = sync.reconcile(rig.ctx, "alert_rule", [rule("a")])
    assert result.error == "version_unsupported" and rig.kibana.calls == []
def test_suspended_tenants_cannot_write_and_other_tenants_are_untouched(rig):
    other = rig.repo.platform.tenants.create("other")
    other_ctx = TenantContext(other.id, "admin", Role.admin, TenantStatus.active)
    rig.sync.reconcile(other_ctx, "alert_rule", [rule("theirs")])
    rig.sync.reconcile(rig.ctx, "alert_rule", [rule("mine")])
    rig.sync.reconcile(rig.ctx, "alert_rule", [])
    assert [r.item_id for r in rig.repo.for_tenant(other_ctx).sre.config_list("alert_rule")] == ["theirs"]
    rig.repo.platform.tenants.set_status(rig.ctx.tenant_id, TenantStatus.suspended)
    with pytest.raises(PermissionError):
        rig.sync.reconcile(rig.ctx, "alert_rule", [rule("x")])
