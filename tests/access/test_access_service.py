from __future__ import annotations

from datetime import timedelta

import pytest

from access_fakes import ServiceEnv
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_api.access.service import AccessError, AccessNotFound, AccessReviewScheduler


def actions(env: ServiceEnv) -> list[str]:
    return [e.action for e in env.tenant_repo.audit.list()]


def test_submit_goes_through_policy_check_to_pending_approval() -> None:
    env = ServiceEnv()
    request = env.submit()
    assert request.state == "pending_approval" and request.requested_by == "builder"
    assert request.access_mode == "read" and request.principal == "SVC_REPORTING"
    assert len(request.policy_results) == 5 and request.plan_preview["statements"]
    assert actions(env).count("access_request.state_changed") == 2
    assert env.platform.executed == []


def test_submit_to_grant_to_revoke_restores_the_platform() -> None:
    env = ServiceEnv()
    env.platform.seed("OTHER_ROLE", "SELECT", 'TABLE "X"."Y"."Z"')
    before = env.platform.snapshot()
    request = env.active()
    assert request.state == "active" and request.grant_id
    grant = env.tenant_repo.access_grants.get(request.grant_id)
    assert grant.state == "active" and grant.expires_at == env.clock() + timedelta(days=7)
    assert env.platform.privileges_of(grant.role_name) and ("member", grant.role_name, "SVC_REPORTING") in \
        env.platform.snapshot()
    env.service.revoke(env.ctx["builder"], request.id)
    assert env.platform.snapshot() == before
    assert env.request(request.id).state == "revoked"
    assert env.tenant_repo.access_grants.get(grant.id).revoked_at == env.clock()


def test_grant_registers_the_external_platform_once() -> None:
    env = ServiceEnv()
    first, second = env.active(), env.active()
    resources = env.tenant_repo.platform_resources.list("external_platform")
    assert len(resources) == 1 and resources[0].provider_id == "snowflake"
    grants = [env.tenant_repo.access_grants.get(r.grant_id) for r in (first, second)]
    assert {g.resource_id for g in grants} == {resources[0].id}


def test_rejection_notifies_the_requester_and_runs_no_connector_call() -> None:
    env = ServiceEnv()
    request = env.submit()
    rejected = env.decide(request.id, "rejected", comment="not needed")
    assert rejected.state == "rejected" and rejected.reason == "not needed"
    event, payload = env.notifier.events[-1]
    assert event == "access_request.rejected" and payload["requested_by"] == "builder"
    assert payload["reason"] == "not needed"
    assert env.platform.executed == [] and env.platform.last_secret is None
    assert env.tenant_repo.access_grants.list() == []
    assert env.grant(request.id).state == "rejected"
    assert env.platform.executed == []


def test_rejection_without_a_comment_gets_a_default_reason() -> None:
    env = ServiceEnv(data_owner="owner")
    request = env.submit()
    assert env.decide(request.id, "rejected", who="owner").reason == "Rejected by the data owner"


def test_comments_are_scrubbed_before_they_are_stored() -> None:
    env = ServiceEnv()
    env.redactor.add_known(env.secret)
    request = env.submit()
    rejected = env.decide(request.id, "rejected", comment=f"leaked {env.secret}")
    assert env.secret not in rejected.reason and env.secret not in str(rejected.approvals)


def test_requester_cannot_decide_and_non_approvers_are_refused() -> None:
    env = ServiceEnv()
    request = env.submit(who="approver")
    for decision in ("approved", "rejected"):
        with pytest.raises(AccessError) as err:
            env.decide(request.id, decision, who="approver")
        assert err.value.code == "separation_of_duties" and err.value.status == 403
    for who in ("viewer", "builder"):
        with pytest.raises(AccessError) as err:
            env.decide(request.id, "approved", who=who)
        assert err.value.code == "insufficient_role"
    assert env.request(request.id).approvals == []


def test_data_owner_is_required_when_defined_and_can_be_any_role() -> None:
    env = ServiceEnv(data_owner="owner")
    request = env.submit()
    assert env.decide(request.id, "approved").state == "pending_approval"
    assert env.grant(request.id).state == "pending_approval" and env.platform.executed == []
    assert env.decide(request.id, "approved", who="owner").state == "approved"
    assert env.grant(request.id).state == "active"


def test_one_person_cannot_fill_both_kinds() -> None:
    env = ServiceEnv(data_owner="owner")
    owner_admin = TenantContext(env.tenant_id, "owner", Role.admin)
    request = env.submit()
    env.service.decide(owner_admin, request.id, "approved")
    with pytest.raises(AccessError) as err:
        env.service.decide(owner_admin, request.id, "approved")
    assert err.value.code == "already_decided"
    assert env.request(request.id).state == "pending_approval"


def test_connector_unavailable_returns_to_approved_and_a_retry_succeeds() -> None:
    env = ServiceEnv(with_secret=False)
    request = env.submit()
    env.decide(request.id, "approved")
    assert env.grant(request.id).state == "approved"
    assert env.platform.executed == [] and "access_request.grant_unavailable" in actions(env)
    env.backend.add(env.admin_ref.name)
    assert env.grant(request.id).state == "active"


def test_missing_integration_warns_at_submission_and_returns_to_approved() -> None:
    env = ServiceEnv(configure=False)
    request = env.submit()
    assert request.plan_preview is None
    assert [r["rule_id"] for r in request.policy_results if not r["passed"]] == ["ACCESS_INTEGRATION_MISSING"]
    env.decide(request.id, "approved")
    assert env.grant(request.id).state == "approved" and env.platform.executed == []


def test_platform_failure_sets_failed_with_the_code_only_and_leaves_no_role() -> None:
    env = ServiceEnv()
    before = env.platform.snapshot()
    request = env.submit()
    env.decide(request.id, "approved")
    env.platform.fail_on = 'GRANT SELECT ON TABLE'
    failed = env.grant(request.id)
    assert failed.state == "failed" and failed.reason == "grant_failed"
    assert env.platform.snapshot() == before
    assert env.tenant_repo.access_grants.list() == []


@pytest.mark.parametrize("flavor", ["write_in_read", "outside_scope", "ownership_statement", "wrong_mode"])
def test_out_of_bounds_plan_fails_closed_without_apply_grant(flavor: str) -> None:
    env = ServiceEnv(flavor=flavor)
    request = env.submit(scope={"databases": ["SALES"]})
    assert request.plan_preview is None and "access_request.preview_unavailable" in actions(env)
    env.decide(request.id, "approved")
    failed = env.grant(request.id)
    assert failed.state == "failed" and failed.reason == "plan_out_of_bounds"
    assert env.hostile[-1].apply_calls == 0 and env.platform.executed == []
    assert env.tenant_repo.access_grants.list() == []
    assert "access_request.plan_rejected" in actions(env)


def test_failure_after_apply_takes_the_permissions_away_again(monkeypatch: pytest.MonkeyPatch) -> None:
    env = ServiceEnv()
    before = env.platform.snapshot()
    request = env.submit()
    env.decide(request.id, "approved")

    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("database down")

    monkeypatch.setattr(env.service, "_review_interval", boom)
    assert env.grant(request.id).state == "failed"
    assert env.platform.snapshot() == before


def test_production_write_is_blocked_at_submission_and_again_in_the_job() -> None:
    env = ServiceEnv(production=True)
    with pytest.raises(AccessError) as err:
        env.submit(mode="write")
    assert err.value.status == 409 and err.value.extra["rule_id"] == "ACCESS_WRITE_PRODUCTION"
    assert env.tenant_repo.access_requests.list() == [] and "access_request.policy_blocked" in actions(env)
    env.write_policy.allow = True
    request = env.submit(mode="write")
    env.decide(request.id, "approved")
    env.write_policy.allow = False
    assert env.grant(request.id).reason == "ACCESS_WRITE_PRODUCTION"
    assert env.platform.executed == []


def test_production_read_and_non_production_write_need_no_governance_switch() -> None:
    assert ServiceEnv(production=True).active(mode="read").state == "active"
    env = ServiceEnv(production=False)
    assert env.active(mode="write").state == "active" and env.write_policy.calls >= 0


def test_unknown_platform_and_bad_inputs() -> None:
    env = ServiceEnv()
    for bad in (dict(duration="P1M"), dict(duration="PT0S"), dict(scope={"warehouses": []})):
        with pytest.raises(AccessError) as err:
            env.submit(**bad)
        assert err.value.status == 422
    with pytest.raises(AccessError) as err:
        env.service.submit(env.ctx["builder"], "oracle", "read", {"databases": ["X"]}, "j", "P1D")
    assert err.value.code == "unknown_platform"
    assert env.tenant_repo.access_requests.list() == []


def test_revoke_rules() -> None:
    env = ServiceEnv()
    request = env.active()
    with pytest.raises(AccessError) as err:
        env.service.revoke(env.ctx["viewer"], request.id)
    assert err.value.status == 403
    env.service.revoke(env.ctx["approver"], request.id)
    with pytest.raises(AccessError) as err:
        env.service.revoke(env.ctx["approver"], request.id)
    assert err.value.code == "invalid_state"
    with pytest.raises(AccessNotFound):
        env.service.revoke(env.ctx["approver"], "missing")
    pending = env.submit()
    with pytest.raises(AccessError):
        env.service.revoke(env.ctx["builder"], pending.id)


def test_revoke_with_unavailable_connector_keeps_the_grant_active() -> None:
    env = ServiceEnv()
    request = env.active()
    env.backend.values.clear()
    with pytest.raises(AccessError) as err:
        env.service.revoke(env.ctx["builder"], request.id)
    assert err.value.status == 503
    assert env.request(request.id).state == "active"
    assert env.tenant_repo.access_grants.get(request.grant_id).state == "active"


def test_expiry_through_sweep_removes_every_permission() -> None:
    env = ServiceEnv()
    env.platform.seed("OTHER_ROLE", "USAGE", 'DATABASE "X"')
    before = env.platform.snapshot()
    request = env.active(duration="PT12H")
    env.clock.advance(hours=11)
    assert env.service.sweep(env.system()).expired == 0
    env.clock.advance(hours=2)
    result = env.service.sweep(env.system())
    assert result.expired == 1 and env.platform.snapshot() == before
    assert env.request(request.id).state == "expired"
    assert env.tenant_repo.access_grants.get(request.grant_id).state == "expired"
    assert env.service.sweep(env.system()).expired == 0


def test_expiry_with_unavailable_connector_is_retried_by_the_next_sweep() -> None:
    env = ServiceEnv()
    request = env.active(duration="PT1H")
    env.clock.advance(hours=2)
    saved = dict(env.backend.values)
    env.backend.values.clear()
    assert env.service.sweep(env.system()).failed == 1
    assert env.request(request.id).state == "active" and "access_grant.revoke_failed" in actions(env)
    env.backend.values.update(saved)
    assert env.service.sweep(env.system()).expired == 1


def test_reviews_are_not_scheduled_unless_the_tenant_sets_an_interval() -> None:
    env = ServiceEnv()
    request = env.active()
    assert env.tenant_repo.access_grants.get(request.grant_id).next_review_at is None
    env.clock.advance(days=5)
    assert env.service.sweep(env.system()).review_due == 0


def test_unreviewed_grant_is_revoked_after_the_grace_period() -> None:
    env = ServiceEnv(settings={"access_review_interval_days": 2, "access_review_grace_days": 3})
    before = env.platform.snapshot()
    request = env.active(duration="P30D")
    env.clock.advance(days=1)
    assert env.service.sweep(env.system()).review_due == 0
    env.clock.advance(days=1)
    assert env.service.sweep(env.system()).review_due == 1
    grant = env.tenant_repo.access_grants.get(request.grant_id)
    assert grant.state == "review_due" and grant.review_deadline == env.clock() + timedelta(days=3)
    assert env.notifier.events[-1][0] == "access_review.due"
    env.clock.advance(days=2)
    assert env.service.sweep(env.system()).revoked == 0
    env.clock.advance(days=1)
    assert env.service.sweep(env.system()).revoked == 1
    assert env.platform.snapshot() == before
    assert env.request(request.id).state == "revoked"


def test_a_reviewed_grant_stays_active_and_is_scheduled_again() -> None:
    env = ServiceEnv(settings={"access_review_interval_days": 2})
    request = env.active(duration="P30D")
    env.clock.advance(days=2)
    env.service.sweep(env.system())
    reviewed = env.service.complete_review(env.ctx["approver"], request.grant_id)
    assert reviewed.state == "active" and reviewed.last_reviewed_at == env.clock()
    assert reviewed.review_deadline is None and reviewed.next_review_at == env.clock() + timedelta(days=2)
    assert env.request(request.id).state == "active"
    env.clock.advance(days=10)
    result = env.service.sweep(env.system())
    assert result.revoked == 0 and result.review_due == 1
    env.service.complete_review(env.ctx["approver"], request.grant_id)
    with pytest.raises(AccessError) as err:
        env.service.complete_review(env.ctx["approver"], request.grant_id)
    assert err.value.code == "review_not_due"


def test_default_grace_is_seven_days() -> None:
    env = ServiceEnv(settings={"access_review_interval_days": 1})
    request = env.active(duration="P30D")
    env.clock.advance(days=1)
    env.service.sweep(env.system())
    assert env.tenant_repo.access_grants.get(request.grant_id).review_deadline == env.clock() + timedelta(days=7)


def test_scheduler_sweeps_active_tenants_and_skips_suspended_ones() -> None:
    env = ServiceEnv()
    request = env.active(duration="PT1H")
    suspended = env.repo.platform.tenants.create("frozen")
    env.repo.platform.tenants.set_status(suspended.id, TenantStatus.suspended)
    env.clock.advance(hours=2)
    results = AccessReviewScheduler(env.repo, env.service, env.clock).run_once()
    assert set(results) == {env.tenant_id} and results[env.tenant_id].expired == 1
    assert env.request(request.id).state == "expired"


def test_every_state_change_is_audited_by_the_repository_and_no_secret_is_logged() -> None:
    env = ServiceEnv()
    request = env.active()
    env.service.revoke(env.ctx["builder"], request.id)
    names = actions(env)
    for expected in ("access_request.submitted", "access_request.approval_recorded", "access_grant.created",
                     "platform_resource.registered", "access_grant.state_changed"):
        assert expected in names
    assert env.secret not in str([e.model_dump(mode="json") for e in env.tenant_repo.audit.list()])
    assert env.secret not in str(env.request(request.id).model_dump(mode="json"))
