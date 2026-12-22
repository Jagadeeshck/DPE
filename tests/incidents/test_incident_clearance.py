from __future__ import annotations

from datetime import timedelta

from incident_helpers import admin_ctx, approve_and_apply, incident_with_env, propose, select


def _applied(world) -> dict:
    ctx = incident_with_env(world, world.backend)
    run = select(world, ctx, propose(world, ctx)[0]["remediation_id"]).json()["run"]
    approve_and_apply(world, run, 2)
    return ctx


def _evaluate(world, ctx):
    return world.client.post(f"/v1/incidents/{ctx['incident']}/evaluate-clearance", headers=world.headers("a"))


def _incident(world, ctx):
    return world.repo.for_tenant(admin_ctx(world, "a")).incidents.get(ctx["incident"])


def test_needs_a_succeeded_apply_run(world) -> None:
    ctx = incident_with_env(world, world.backend)
    resp = _evaluate(world, ctx)
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "no_completed_remediation"
    run = select(world, ctx, propose(world, ctx)[0]["remediation_id"]).json()["run"]
    assert _evaluate(world, ctx).status_code == 409  # a plan run alone is not a completed remediation
    assert run["incident_id"] == ctx["incident"]


def test_inside_the_window_it_only_observes(world) -> None:
    ctx = _applied(world)
    world.gateway.set_health("res-1", "healthy")
    body = _evaluate(world, ctx).json()
    assert body["status"] == "observing" and body["observe_until"]
    assert _incident(world, ctx).state.value == "open"


def test_unknown_never_changes_state(world) -> None:
    ctx = _applied(world)
    world.clock.shift = timedelta(seconds=901)
    world.gateway.status = "degraded"
    assert _evaluate(world, ctx).json()["status"] == "unknown"
    world.gateway.set_health("res-1", "unknown")
    assert _evaluate(world, ctx).json()["status"] == "unknown"
    assert _incident(world, ctx).state.value == "open"
    repo = world.repo.for_tenant(admin_ctx(world, "a"))
    assert repo.remediations.list(ctx["incident"])[0].outcome is None


def test_healthy_after_the_window_clears_and_records_outcome(world) -> None:
    ctx = _applied(world)
    world.clock.shift = timedelta(seconds=901)
    world.gateway.set_health("res-1", "healthy")
    body = _evaluate(world, ctx).json()
    assert body["status"] == "cleared" and body["incident"]["state"] == "cleared" and body["incident"]["cleared_at"]
    repo = world.repo.for_tenant(admin_ctx(world, "a"))
    assert repo.remediations.list(ctx["incident"])[0].outcome == "cleared"
    events = [e for e in repo.audit.list() if e.action == "incident.cleared"]
    assert len(events) == 1 and events[0].metadata["run_id"] == body["run_id"]
    assert _evaluate(world, ctx).json()["status"] == "cleared"  # idempotent


def test_unhealthy_after_the_window_records_not_cleared(world) -> None:
    ctx = _applied(world)
    world.clock.shift = timedelta(seconds=901)
    world.gateway.set_health("res-1", "degraded")
    assert _evaluate(world, ctx).json()["status"] == "not_cleared"
    assert _incident(world, ctx).state.value == "open"
    repo = world.repo.for_tenant(admin_ctx(world, "a"))
    assert repo.remediations.list(ctx["incident"])[0].outcome == "not_cleared"


def test_window_comes_from_tenant_settings(world) -> None:
    ctx = _applied(world)
    world.repo.platform.tenants.get(world.tenant_ids["a"]).settings["incident_observation_window_seconds"] = 60
    world.gateway.set_health("res-1", "healthy")
    world.clock.shift = timedelta(seconds=30)
    assert _evaluate(world, ctx).json()["status"] == "observing"
    world.clock.shift = timedelta(seconds=61)
    assert _evaluate(world, ctx).json()["status"] == "cleared"
