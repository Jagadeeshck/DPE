"""Property 44: access grant lifecycle (revoke, expiry, reviews, production write rule)."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from access_fakes import ServiceEnv
from access_strategies import IDENT, MODES, scopes
from dpe_api.access.service import AccessError

PRIVILEGES = st.sampled_from(["USAGE", "SELECT", "INSERT", "OWNERSHIP"])
SEEDS = st.lists(st.tuples(IDENT, PRIVILEGES, IDENT), max_size=4)


def _seed(env: ServiceEnv, seeds: list[tuple[str, str, str]]) -> None:
    for role, privilege, name in seeds:
        env.platform.seed(f"OTHER_{role}", privilege, f'DATABASE "{name}"')


# Feature: dpe-multitenant-platform, Property 44: Access grant lifecycle
@settings(max_examples=100, deadline=None)
@given(seeds=SEEDS, requests=st.lists(st.tuples(scopes(), MODES, st.booleans()), min_size=1, max_size=3),
       order=st.randoms(use_true_random=False))
def test_apply_then_revoke_returns_the_platform_to_its_prior_permissions(
        seeds: list[tuple[str, str, str]], requests: list[tuple[dict[str, Any], str, bool]], order: Any) -> None:
    env = ServiceEnv()
    _seed(env, seeds)
    before = env.platform.snapshot()
    active = [env.active(scope=scope, mode=mode, principal="svc" if principal else None)
              for scope, mode, principal in requests]
    assert all(r.state == "active" for r in active)
    assert env.platform.snapshot() != before
    order.shuffle(active)
    for request in active:
        env.service.revoke(env.ctx["builder"], request.id)
    assert env.platform.snapshot() == before
    assert {g.state for g in env.tenant_repo.access_grants.list()} == {"revoked"}
    # revoking is idempotent on the platform: the grant is gone and a second attempt is refused by state
    for request in active:
        try:
            env.service.revoke(env.ctx["builder"], request.id)
            raise AssertionError("second revoke must be refused")
        except AccessError as exc:
            assert exc.code == "invalid_state"
    assert env.platform.snapshot() == before


# Feature: dpe-multitenant-platform, Property 44: Access grant lifecycle
@settings(max_examples=100, deadline=None)
@given(seeds=SEEDS, scope=scopes(), mode=MODES, hours=st.integers(min_value=1, max_value=24 * 30),
       early_minutes=st.integers(min_value=1, max_value=59))
def test_expiry_removes_every_permission_the_grant_created(
        seeds: list[tuple[str, str, str]], scope: dict[str, Any], mode: str, hours: int, early_minutes: int) -> None:
    env = ServiceEnv()
    _seed(env, seeds)
    before = env.platform.snapshot()
    request = env.active(scope=scope, mode=mode, duration=f"PT{hours}H")
    env.clock.advance(hours=hours - 1, minutes=60 - early_minutes)
    assert env.service.sweep(env.system()).expired == 0
    assert env.request(request.id).state == "active" and env.platform.snapshot() != before
    env.clock.advance(minutes=early_minutes)
    assert env.service.sweep(env.system()).expired == 1
    assert env.platform.snapshot() == before
    assert env.request(request.id).state == "expired"
    assert env.tenant_repo.access_grants.get(request.grant_id).state == "expired"


# Feature: dpe-multitenant-platform, Property 44: Access grant lifecycle
@settings(max_examples=100, deadline=None)
@given(scope=scopes(), mode=MODES, interval=st.integers(min_value=1, max_value=10),
       grace=st.integers(min_value=0, max_value=10), reviewed=st.booleans(), extra_days=st.integers(0, 3))
def test_unreviewed_grants_are_revoked_after_the_grace_period_and_reviewed_ones_stay(
        scope: dict[str, Any], mode: str, interval: int, grace: int, reviewed: bool, extra_days: int) -> None:
    env = ServiceEnv(settings={"access_review_interval_days": interval, "access_review_grace_days": grace})
    before = env.platform.snapshot()
    request = env.active(scope=scope, mode=mode, duration="P300D")
    env.clock.advance(days=interval, seconds=-1)
    assert env.service.sweep(env.system()).review_due == 0
    env.clock.advance(seconds=1)
    assert env.service.sweep(env.system()).review_due == 1
    deadline = env.clock() + timedelta(days=grace)
    assert env.tenant_repo.access_grants.get(request.grant_id).review_deadline == deadline
    if reviewed:
        env.service.complete_review(env.ctx["approver"], request.grant_id)
        env.clock.advance(days=min(grace + extra_days, interval - 1))
        result = env.service.sweep(env.system())
        assert result.revoked == 0 and result.review_due == 0
        assert env.request(request.id).state == "active" and env.platform.snapshot() != before
    else:
        if grace > 0:
            env.clock.advance(days=grace, seconds=-1)
            assert env.service.sweep(env.system()).revoked == 0
            assert env.request(request.id).state == "review_due"
            env.clock.advance(seconds=1)
        env.clock.advance(days=extra_days)
        assert env.service.sweep(env.system()).revoked == 1
        assert env.platform.snapshot() == before
        assert env.request(request.id).state == "revoked"


# Feature: dpe-multitenant-platform, Property 44: Access grant lifecycle
@settings(max_examples=100, deadline=None)
@given(scope=scopes(), mode=MODES, production=st.booleans(), allowed=st.booleans(), flip=st.booleans())
def test_write_on_a_production_platform_is_accepted_only_when_the_policy_allows_it(
        scope: dict[str, Any], mode: str, production: bool, allowed: bool, flip: bool) -> None:
    env = ServiceEnv(production=production, allow_write=allowed)
    before = env.platform.snapshot()
    refused = mode == "write" and production and not allowed
    if refused:
        try:
            env.submit(mode=mode, scope=scope)
            raise AssertionError("a production write must be refused without allow_external_write")
        except AccessError as exc:
            assert exc.status == 409 and exc.extra["rule_id"] == "ACCESS_WRITE_PRODUCTION"
        assert env.tenant_repo.access_requests.list() == []
        assert env.platform.executed == [] and env.platform.last_secret is None
        return
    request = env.submit(mode=mode, scope=scope)
    env.decide(request.id, "approved")
    if flip:
        env.write_policy.allow = False
    final = env.grant(request.id)
    if flip and mode == "write" and production:
        assert final.state == "failed" and final.reason == "ACCESS_WRITE_PRODUCTION"
        assert env.platform.snapshot() == before and env.platform.executed == []
    else:
        assert final.state == "active"
