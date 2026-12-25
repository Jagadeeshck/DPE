"""Repository contract 1.11.0 (migration 0012): SRE records. Runs against the in-memory and PostgreSQL stores."""
from __future__ import annotations
import threading
from datetime import datetime, timedelta, timezone
import pytest
from dpe.tenancy import TenantStatus
from dpe_store import StoreError, TenantSuspendedError
NOW = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
SCOPE = {"environment_ids": ["dev"], "resource_types": ["kafka"], "runbook_ids": ["lag-high"]}
def _approval(sre, max_uses=1, expires=NOW + timedelta(days=1)):
    return sre.approval_create(SCOPE, "low", expires, max_uses, "approver")
def test_config_sync_lifecycle(repo, ctx_a):
    sre = repo.for_tenant(ctx_a).sre
    first = sre.config_put("slo", "orders", {"id": "orders", "target": 0.99})
    assert (first.sync_state, first.sync_error, first.pending_delete) == ("pending", None, False)
    failed = sre.config_mark("slo", "orders", "observability_unavailable")
    assert (failed.sync_state, failed.sync_error, failed.sync_attempts) == ("sync_failed", "observability_unavailable", 1)
    again = sre.config_put("slo", "orders", {"id": "orders", "target": 0.95})
    assert again.id == first.id and again.body["target"] == 0.95 and again.sync_state == "pending"
    assert again.sync_error is None
    synced = sre.config_mark("slo", "orders")
    assert synced.sync_state == "synced" and synced.synced_at is not None
    marked = sre.config_mark_delete("slo", "orders")
    assert marked.pending_delete and marked.sync_state == "pending"
    sre.config_mark("slo", "orders", "sync_error")
    assert sre.config_get("slo", "orders").pending_delete is True
    sre.config_mark("slo", "orders")  # a successful delete removes the record
    assert sre.config_list("slo") == [] and sre.config_mark("slo", "missing") is None
    assert sre.config_mark_delete("slo", "missing") is None
def test_unknown_kinds_are_refused(repo, ctx_a):
    sre = repo.for_tenant(ctx_a).sre
    with pytest.raises(StoreError):
        sre.config_put("incident", "x", {})
    with pytest.raises(StoreError):
        sre.record_put("slo", "x", {})
def test_records_are_upserted_and_isolated_by_tenant(repo, ctx_a, ctx_b):
    a, b = repo.for_tenant(ctx_a).sre, repo.for_tenant(ctx_b).sre
    a.record_put("oncall_schedule", "primary", {"escalation": ["u1"]})
    a.record_put("oncall_schedule", "primary", {"escalation": ["u2"]})
    a.config_put("alert_rule", "cpu", {"id": "cpu"})
    approval = _approval(a)
    assert [r.body for r in a.record_list("oncall_schedule")] == [{"escalation": ["u2"]}]
    assert b.record_list("oncall_schedule") == [] and b.record_get("oncall_schedule", "primary") is None
    assert b.config_list("alert_rule") == [] and b.config_get("alert_rule", "cpu") is None
    assert b.approval_list() == [] and b.approval_get(approval.id) is None
    assert b.approval_consume(approval.id, NOW) is None and b.approval_delete(approval.id) is False
    assert b.record_delete("oncall_schedule", "primary") is False
    b.record_put("oncall_schedule", "primary", {"escalation": ["b"]})  # same item id in another tenant
    assert a.record_get("oncall_schedule", "primary").body == {"escalation": ["u2"]}
    assert a.approval_get(approval.id).uses == 0
def test_standing_approval_consume_checks_uses_and_expiry(repo, ctx_a):
    sre = repo.for_tenant(ctx_a).sre
    approval = _approval(sre, max_uses=2)
    assert sre.approval_consume(approval.id, NOW).uses == 1
    assert sre.approval_consume(approval.id, NOW).uses == 2
    assert sre.approval_consume(approval.id, NOW) is None and sre.approval_get(approval.id).uses == 2
    expired = _approval(sre, max_uses=5, expires=NOW)
    assert sre.approval_consume(expired.id, NOW) is None  # expires_at is exclusive
    assert sre.approval_consume(expired.id, NOW - timedelta(seconds=1)).uses == 1
    assert sre.approval_consume("not-an-id", NOW) is None
    with pytest.raises(StoreError):
        sre.approval_update(approval.id, uses=0)
    assert sre.approval_update(approval.id, max_uses=9).max_uses == 9
    assert sre.approval_delete(approval.id) is True and sre.approval_get(approval.id) is None
def test_concurrent_consume_spends_each_use_once(repo, ctx_a, request):
    sre = repo.for_tenant(ctx_a).sre
    approval = _approval(sre, max_uses=3)
    views = [sre]
    if type(repo).__name__ == "PostgresRepository":  # separate repository instances, as in separate processes
        from dpe_store.postgres import PostgresRepository
        others = [PostgresRepository(request.getfixturevalue("postgres_url")) for _ in range(3)]
        request.addfinalizer(lambda: [o.dispose() for o in others])
        views += [o.for_tenant(ctx_a).sre for o in others]
    results, gate = [], threading.Barrier(12)
    def spend(view):
        gate.wait()
        results.append(view.approval_consume(approval.id, NOW))
    threads = [threading.Thread(target=spend, args=(views[i % len(views)],)) for i in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    won = [r for r in results if r is not None]
    assert len(won) == 3 and sorted(r.uses for r in won) == [1, 2, 3]
    assert sre.approval_get(approval.id).uses == 3
def test_suspended_tenant_cannot_write_but_bookkeeping_continues(repo, ctx_a):
    sre = repo.for_tenant(ctx_a).sre
    approval = _approval(sre)
    sre.config_put("slo", "orders", {"id": "orders"})
    repo.platform.tenants.set_status(ctx_a.tenant_id, TenantStatus.suspended)
    with pytest.raises(TenantSuspendedError):
        sre.config_put("slo", "x", {})
    with pytest.raises(TenantSuspendedError):
        sre.config_mark_delete("slo", "orders")
    with pytest.raises(TenantSuspendedError):
        sre.record_put("oncall_schedule", "p", {})
    with pytest.raises(TenantSuspendedError):
        _approval(sre)
    with pytest.raises(TenantSuspendedError):
        sre.approval_consume(approval.id, NOW)
    assert sre.approval_get(approval.id).uses == 0 and [c.item_id for c in sre.config_list("slo")] == ["orders"]
    sre.record_put("handover_report", "h1", {"x": 1})  # system bookkeeping stays writable
    sre.record_put("alert_group", "g1", {"x": 1})
    sre.state_set_shift_start(NOW)
    assert sre.state_add_alert_counts(2, 1).alert_volume == 2
    assert sre.config_mark("slo", "orders").sync_state == "synced"
    assert [r.item_id for r in sre.record_list("handover_report")] == ["h1"]
def test_state_counters_and_shift_start(repo, ctx_a, ctx_b):
    sre = repo.for_tenant(ctx_a).sre
    assert sre.state_get().shift_start is None and sre.state_get().alert_volume == 0
    sre.state_set_shift_start(NOW)
    assert sre.state_get().shift_start == NOW
    sre.state_add_alert_counts(3, 1)
    state = sre.state_add_alert_counts(2, 0)
    assert (state.alert_volume, state.alert_suppressed, state.shift_start) == (5, 1, NOW)
    sre.state_set_shift_start(None)
    assert sre.state_get().shift_start is None and sre.state_get().alert_volume == 5
    assert repo.for_tenant(ctx_b).sre.state_get().alert_volume == 0
