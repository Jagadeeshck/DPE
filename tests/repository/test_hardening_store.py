"""Repository contract 1.7.0 (migration 0008): incident source_ref, remediation claim, triage records, access notices,
revoke request and webhook audit throttle. Runs against the in-memory and PostgreSQL implementations."""
from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from dpe.tenancy import TenantStatus
from dpe_store import InvalidTransitionError, TenantSuspendedError
from test_incidents_access_store import SCOPE, _active_request, _audited, _later, _ref, _remediation  # noqa: F401
from test_incidents_access_store import incident_a, run_a  # noqa: F401  (fixtures)

WINDOW = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)


def test_incident_source_ref_lookup_and_create_or_get(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    first, created = t.incidents.create_or_get("high", "lag", source_ref="ext-1")
    assert created is True and t.incidents.get_by_source_ref("ext-1") == first
    again, created = _audited(t, lambda: t.incidents.create_or_get("low", "other", source_ref="ext-1"))[0]
    assert created is False and again == first and len(t.incidents.list()) == 1
    plain_a, c1 = t.incidents.create_or_get("low", "x")
    plain_b, c2 = t.incidents.create_or_get("low", "y")
    assert c1 and c2 and plain_a.id != plain_b.id and t.incidents.get_by_source_ref("missing") is None
    other = repo.for_tenant(ctx_b)
    assert other.incidents.get_by_source_ref("ext-1") is None
    theirs, created = other.incidents.create_or_get("low", "same ref", source_ref="ext-1")
    assert created is True and theirs.id != first.id and theirs.tenant_id == ctx_b.tenant_id


def test_create_or_get_audits_only_the_creation(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    _, events = _audited(t, lambda: t.incidents.create_or_get("low", "a", source_ref="r"))
    assert events == 1
    _, events = _audited(t, lambda: t.incidents.create_or_get("low", "a", source_ref="r"))
    assert events == 0


def test_remediation_claim_is_exclusive_and_releasable(repo, ctx_a, ctx_b, env_a, incident_a, run_a):  # noqa: F811
    t = repo.for_tenant(ctx_a)
    run, bp = run_a
    rem = _remediation(t, incident_a, env_a)
    claimed, events = _audited(t, lambda: t.remediations.claim_selected(rem.id))
    assert events == 1 and claimed.state == "selected" and claimed.run_id is None
    assert claimed.selected_by == ctx_a.user_id and claimed.selected_at is not None
    assert t.remediations.claim_selected(rem.id) is None
    with pytest.raises(InvalidTransitionError):
        t.remediations.mark_selected(rem.id, run.id, bp.id)
    released, events = _audited(t, lambda: t.remediations.release_claim(rem.id))
    assert events == 1 and released.state == "proposed"
    assert released.selected_by is None and released.selected_at is None
    with pytest.raises(InvalidTransitionError):
        t.remediations.release_claim(rem.id)
    assert t.remediations.claim_selected(rem.id) is not None
    done, events = _audited(t, lambda: t.remediations.finalize_selected(rem.id, run.id, bp.id))
    assert events == 1 and done.run_id == run.id and done.blueprint_id == bp.id and done.state == "selected"
    with pytest.raises(InvalidTransitionError):
        t.remediations.finalize_selected(rem.id, run.id, bp.id)
    with pytest.raises(InvalidTransitionError):
        t.remediations.release_claim(rem.id)
    assert t.remediations.set_outcome(rem.id, "cleared").outcome == "cleared"


def test_remediation_claim_cross_tenant_and_bad_ids_look_missing(repo, ctx_a, ctx_b, env_a, incident_a, run_a):  # noqa
    t = repo.for_tenant(ctx_a)
    run, bp = run_a
    rem = _remediation(t, incident_a, env_a)
    other = repo.for_tenant(ctx_b)
    assert other.remediations.claim_selected(rem.id) is None
    assert other.remediations.finalize_selected(rem.id, run.id, bp.id) is None
    assert other.remediations.release_claim(rem.id) is None
    assert t.remediations.claim_selected("not-a-uuid") is None
    assert t.remediations.get(rem.id).state == "proposed"
    t.remediations.claim_selected(rem.id)
    assert t.remediations.finalize_selected(rem.id, "not-a-uuid", bp.id) is None
    assert t.remediations.finalize_selected(rem.id, run.id, "not-a-uuid") is None


def test_triage_reserve_complete_release(repo, ctx_a, ctx_b, incident_a):  # noqa: F811
    t = repo.for_tenant(ctx_a)
    entry, fresh = t.triage.reserve(incident_a.id)
    assert fresh is True and entry.state == "reserved" and entry.incident_id == incident_a.id
    assert entry.triaged_at is None and t.triage.get(incident_a.id) == entry
    again, fresh = t.triage.reserve(incident_a.id)
    assert fresh is False and again == entry
    done = t.triage.complete(incident_a.id, ["disk"], "full disk", ["resize"], ["approve resize"])
    assert done.state == "done" and done.triaged_at is not None and done.cause_kinds == ["disk"]
    assert done.summary == "full disk" and done.actions == ["resize"] and done.pending_decisions == ["approve resize"]
    assert t.triage.release(incident_a.id) is False and t.triage.get(incident_a.id) == done
    assert t.triage.reserve(incident_a.id) == (done, False) and t.triage.list() == [done]
    second = t.incidents.create("low", "second")
    assert t.triage.reserve(second.id)[1] is True
    assert t.triage.release(second.id) is True and t.triage.get(second.id) is None
    assert t.triage.reserve(second.id)[1] is True
    assert t.triage.complete(str(uuid.uuid4()), [], "", [], []) is None
    assert t.triage.reserve("not-a-uuid") is None and t.triage.reserve(str(uuid.uuid4())) is None


def test_triage_cross_tenant_looks_missing(repo, ctx_a, ctx_b, incident_a):  # noqa: F811
    t = repo.for_tenant(ctx_a)
    t.triage.reserve(incident_a.id)
    other = repo.for_tenant(ctx_b)
    assert other.triage.reserve(incident_a.id) is None
    assert other.triage.get(incident_a.id) is None and other.triage.list() == []
    assert other.triage.complete(incident_a.id, ["x"], "s", [], []) is None
    assert other.triage.release(incident_a.id) is False
    assert t.triage.get(incident_a.id).state == "reserved"


def test_triage_stays_writable_while_suspended(repo, ctx_a, incident_a):  # noqa: F811
    t = repo.for_tenant(ctx_a)
    repo.platform.tenants.set_status(ctx_a.tenant_id, TenantStatus.suspended)
    entry, fresh = t.triage.reserve(incident_a.id)
    assert fresh is True and t.triage.complete(incident_a.id, [], "s", [], []).state == "done"
    assert entry.incident_id == incident_a.id


def test_access_notices_per_user_read_state_and_isolation(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    req = _active_request(t)
    first = t.access_notices.create("u1", req.id, "granted", "Access granted")
    second = t.access_notices.create("u1", req.id, "expiring", "Expires soon")
    t.access_notices.create("u2", req.id, "granted", "Access granted")
    assert first.read_at is None and first.kind == "granted" and first.message == "Access granted"
    assert [n.id for n in t.access_notices.list_for_user("u1")] == [first.id, second.id]
    assert [n.user_id for n in t.access_notices.list_for_user("u2")] == ["u2"]
    assert t.access_notices.list_for_user("nobody") == []
    read = t.access_notices.mark_read(first.id)
    assert read.read_at is not None and t.access_notices.mark_read(first.id) == read
    assert [n.id for n in t.access_notices.list_for_user("u1", unread_only=True)] == [second.id]
    other = repo.for_tenant(ctx_b)
    assert other.access_notices.list_for_user("u1") == [] and other.access_notices.mark_read(first.id) is None
    assert other.access_notices.create("u1", req.id, "granted") is None
    assert t.access_notices.create("u1", "not-a-uuid", "granted") is None
    assert t.access_notices.mark_read("not-a-uuid") is None


def test_request_revoke_is_idempotent_and_state_checked(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    req = _active_request(t)
    grant = t.access_grants.create(req.id, "snowflake", "read", SCOPE, "DPE_r", None, [], _later())
    assert grant.revoke_requested_at is None
    marked, events = _audited(t, lambda: t.access_grants.request_revoke(grant.id))
    assert events == 1 and marked.revoke_requested_at is not None and marked.state == "active"
    again, events = _audited(t, lambda: t.access_grants.request_revoke(grant.id))
    assert events == 0 and again == marked and t.access_grants.get(grant.id) == marked
    assert repo.for_tenant(ctx_b).access_grants.request_revoke(grant.id) is None
    assert t.access_grants.request_revoke("not-a-uuid") is None
    cleared = t.access_grants.set_state(grant.id, "revoked", revoked_at=datetime.now(timezone.utc),
                                        revoke_requested_at=None)
    assert cleared.state == "revoked" and cleared.revoke_requested_at is None
    with pytest.raises(InvalidTransitionError):
        t.access_grants.request_revoke(grant.id)


def test_webhook_throttle_counts_per_window_and_prunes(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    reg = t.dataobs_registrations.set(_ref(ctx_a))
    assert [t.webhook_throttle.hit(reg.id, WINDOW) for _ in range(3)] == [1, 2, 3]
    later = WINDOW + timedelta(minutes=1)
    assert t.webhook_throttle.hit(reg.id, later) == 1
    other = repo.for_tenant(ctx_b)
    assert other.webhook_throttle.hit(reg.id, WINDOW) is None and other.webhook_throttle.prune(later) == 0
    assert t.webhook_throttle.hit("not-a-uuid", WINDOW) is None
    assert t.webhook_throttle.prune(later) == 1
    assert t.webhook_throttle.hit(reg.id, WINDOW) == 1 and t.webhook_throttle.hit(reg.id, later) == 2


def test_webhook_throttle_appends_no_audit_and_works_while_suspended(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    reg = t.dataobs_registrations.set(_ref(ctx_a))
    _, events = _audited(t, lambda: t.webhook_throttle.hit(reg.id, WINDOW))
    assert events == 0
    repo.platform.tenants.set_status(ctx_a.tenant_id, TenantStatus.suspended)
    assert t.webhook_throttle.hit(reg.id, WINDOW) == 2


def test_suspended_tenant_cannot_write_new_records(repo, ctx_a, env_a, incident_a, run_a):  # noqa: F811
    t = repo.for_tenant(ctx_a)
    run, bp = run_a
    rem = _remediation(t, incident_a, env_a)
    req = _active_request(t)
    grant = t.access_grants.create(req.id, "snowflake", "read", SCOPE, "DPE_r", None, [], _later())
    notice = t.access_notices.create("u1", req.id, "granted")
    claimed = _remediation(t, incident_a, env_a)
    t.remediations.claim_selected(claimed.id)
    repo.platform.tenants.set_status(ctx_a.tenant_id, TenantStatus.suspended)
    writes = [
        lambda: t.incidents.create_or_get("low", "x", source_ref="s"),
        lambda: t.remediations.claim_selected(rem.id),
        lambda: t.remediations.release_claim(claimed.id),
        lambda: t.remediations.finalize_selected(claimed.id, run.id, bp.id),
        lambda: t.access_grants.request_revoke(grant.id),
        lambda: t.access_notices.create("u1", req.id, "x"),
        lambda: t.access_notices.mark_read(notice.id),
    ]
    for write in writes:
        with pytest.raises(TenantSuspendedError):
            write()
    assert t.remediations.get(rem.id).state == "proposed" and t.access_grants.get(grant.id) == grant
    assert t.access_notices.list_for_user("u1") == [notice]


def test_new_audit_events_carry_no_secret_material(repo, ctx_a, env_a, incident_a):  # noqa: F811
    t = repo.for_tenant(ctx_a)
    marker = f"marker-{secrets.token_hex(8)}"
    t.incidents.create_or_get("low", marker, source_ref=marker)
    rem = _remediation(t, incident_a, env_a)
    t.remediations.claim_selected(rem.id)
    t.remediations.release_claim(rem.id)
    actions = {e.action for e in t.audit.list()}
    assert {"remediation.claimed", "remediation.claim_released"} <= actions
    assert all(marker not in str(e.metadata) for e in t.audit.list())
    assert t.audit.first_broken_link() is None
