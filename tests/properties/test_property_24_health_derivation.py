"""Property 24: health derivation never invents health."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from hypothesis import given, settings, strategies as st

from dpe.tenancy import Role, TenantContext
from dpe_obs import ElasticsearchGateway, Observation, derive_health, evaluate_versions
from dpe_obs.models import TENANT_FIELD, TimeRange

NOW = datetime(2025, 6, 1, 12, 0, tzinfo=timezone.utc)
STALENESS = st.timedeltas(min_value=timedelta(seconds=1), max_value=timedelta(days=2))
SOURCES = st.from_regex(r"[a-z][a-z0-9/-]{0,20}", fullmatch=True)
LEVELS = st.sampled_from(["ok", "warn", "critical"])


def _observation(source: str, metric: str, age: timedelta, level: str, value) -> Observation:
    return Observation(source=source, metric=metric, observed_at=NOW - age, value=value, level=level)


def _observations(min_age: timedelta, max_age: timedelta, max_size: int = 8):
    return st.lists(
        st.builds(
            _observation, SOURCES, st.text(min_size=1, max_size=10),
            st.timedeltas(min_value=min_age, max_value=max_age), LEVELS,
            st.one_of(st.none(), st.floats(allow_nan=False, allow_infinity=False), st.text(max_size=5)),
        ),
        max_size=max_size,
    )


def _check_evidence(status, observations):
    """Evidence entries name a source and an observation time, and come from the given observations."""
    known = {(o.source, o.observed_at, o.metric) for o in observations}
    assert [e.observed_at for e in status.evidence] == sorted((e.observed_at for e in status.evidence), reverse=True)
    for item in status.evidence:
        assert item.source and item.observed_at is not None
        assert (item.source, item.observed_at, item.metric) in known


# Feature: dpe-multitenant-platform, Property 24: Health derivation never invents health
@settings(max_examples=200)
@given(staleness=STALENESS, data=st.data())
def test_no_observations_or_only_stale_ones_give_unknown(staleness, data):
    stale = data.draw(_observations(staleness + timedelta(microseconds=1), staleness + timedelta(days=30)))
    status = derive_health(stale, NOW, staleness)
    assert status.state == "unknown"
    _check_evidence(status, stale)
    assert derive_health([], NOW, staleness).state == "unknown"
    assert derive_health([], NOW, staleness).evidence == []


# Feature: dpe-multitenant-platform, Property 24: Health derivation never invents health
@settings(max_examples=200)
@given(staleness=STALENESS, data=st.data())
def test_derived_state_other_than_unknown_has_fresh_evidence(staleness, data):
    fresh = data.draw(_observations(timedelta(0), staleness, max_size=6).filter(bool))
    stale = data.draw(_observations(staleness + timedelta(microseconds=1), staleness + timedelta(days=30), max_size=4))
    mixed = data.draw(st.permutations(fresh + stale))
    status = derive_health(list(mixed), NOW, staleness)
    assert status.state != "unknown"
    assert status.evidence, "a state other than unknown must list its evidence"
    _check_evidence(status, fresh)
    assert all(NOW - e.observed_at <= staleness for e in status.evidence)
    levels = {o.level for o in fresh}
    expected = "unhealthy" if "critical" in levels else "degraded" if "warn" in levels else "healthy"
    assert status.state == expected


# Feature: dpe-multitenant-platform, Property 24: Health derivation never invents health
@settings(max_examples=200)
@given(staleness=STALENESS, observations=_observations(timedelta(seconds=-3600), timedelta(days=3)))
def test_state_is_healthy_only_with_a_fresh_observation_for_any_input(staleness, observations):
    """Includes future-dated observations: they never count as fresh and never produce a state by themselves."""
    status = derive_health(observations, NOW, staleness)
    fresh = [o for o in observations if timedelta(0) <= NOW - o.observed_at <= staleness]
    if status.state != "unknown":
        assert fresh and status.evidence
        assert {(e.source, e.observed_at) for e in status.evidence} == {(o.source, o.observed_at) for o in fresh}
    else:
        assert not fresh
        assert all(e.observed_at <= NOW for e in status.evidence)
    if status.state == "healthy":
        assert all(o.level == "ok" for o in fresh)


# Feature: dpe-multitenant-platform, Property 24: Health derivation never invents health
@settings(max_examples=100)
@given(staleness=STALENESS, level=LEVELS)
def test_the_staleness_boundary_is_inclusive_and_one_tick_later_is_unknown(staleness, level):
    on_edge = [_observation("s", "m", staleness, level, 1)]
    assert derive_health(on_edge, NOW, staleness).state != "unknown"
    beyond = [_observation("s", "m", staleness + timedelta(microseconds=1), level, 1)]
    assert derive_health(beyond, NOW, staleness).state == "unknown"


class _Client:
    def __init__(self, hits):
        self.hits = hits

    def search(self, *, index, body, request_timeout):
        return {"hits": {"hits": [{"_source": h} for h in self.hits]}}


# Feature: dpe-multitenant-platform, Property 24: Health derivation never invents health
@settings(max_examples=100)
@given(ages=st.lists(st.timedeltas(min_value=timedelta(minutes=6), max_value=timedelta(days=5)), max_size=5))
def test_gateway_reports_unknown_for_resources_with_no_fresh_data(ages):
    tenant = "tenant-a"
    docs = [{TENANT_FIELD: tenant, "dpe.resource_id": "r1", "metric": "up", "level": "ok", "dpe.component": "kafka",
             "@timestamp": (NOW - age).isoformat()} for age in ages]
    gateway = ElasticsearchGateway(_Client(docs), lambda: evaluate_versions("9.6.0", "9.6.0"), clock=lambda: NOW)
    ctx = TenantContext(tenant_id=tenant, user_id="u1", role=Role.viewer)
    result = gateway.health(ctx, ["r1", "r2"], TimeRange(start=NOW - timedelta(days=6), end=NOW))
    assert [(s.resource_id, s.state) for s in result.data] == [("r1", "unknown"), ("r2", "unknown")]
