"""Hardening wave 2: atomic remediation select, webhook dedupe and throttled bad-signature audit."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi import HTTPException

from dpe_api.incidents import routes as incident_routes
from incident_helpers import admin_ctx, hook, incident_with_env, propose, register, select


def _repo(world, tenant: str = "a"):
    return world.repo.for_tenant(admin_ctx(world, tenant))


def test_concurrent_double_select_gives_one_success_one_409_and_one_new_version(world) -> None:
    ctx = incident_with_env(world, world.backend)
    remediation_id = propose(world, ctx)[0]["remediation_id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: select(world, ctx, remediation_id), range(2)))
    codes = sorted(r.status_code for r in results)
    assert codes == [202, 409]
    loser = next(r for r in results if r.status_code == 409)
    assert loser.json()["detail"]["code"] == "remediation_already_selected"
    assert len(_repo(world).blueprints.versions(ctx["env"])) == 2  # version 1 plus exactly one remediation version


def test_a_claim_held_by_someone_else_is_409_without_a_new_version(world) -> None:
    ctx = incident_with_env(world, world.backend)
    remediation_id = propose(world, ctx)[0]["remediation_id"]
    assert _repo(world).remediations.claim_selected(remediation_id) is not None
    resp = select(world, ctx, remediation_id)
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "remediation_already_selected"
    assert len(_repo(world).blueprints.versions(ctx["env"])) == 1


def test_claim_is_released_when_run_creation_fails(world, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = incident_with_env(world, world.backend)
    remediation_id = propose(world, ctx)[0]["remediation_id"]

    def boom(*_args, **_kwargs):
        raise HTTPException(status_code=503, detail="runner_down")
    monkeypatch.setattr(incident_routes, "start_plan_run", boom)
    assert select(world, ctx, remediation_id).status_code == 503
    assert _repo(world).remediations.get(remediation_id).state == "proposed"
    monkeypatch.undo()
    again = select(world, ctx, remediation_id)  # not "already selected": the claim was given back
    assert again.status_code == 409 and again.json()["detail"]["code"] == "remediation_stale"


def test_duplicate_source_ref_webhook_yields_one_incident(world) -> None:
    reg, key = register(world, world.backend)
    payload = {"incident_id": "dup-1", "title": "t", "severity": "low"}
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: hook(world, reg, key, payload), range(4)))
    assert {r.status_code for r in responses} == {202}
    assert len({r.json()["id"] for r in responses}) == 1
    assert len(_repo(world).incidents.list()) == 1
    assert len([e for e in _repo(world).audit.list() if e.action == "incident.opened"]) == 1


def test_repeated_bad_signatures_write_one_audit_event_per_window_and_registration(world) -> None:
    reg, key = register(world, world.backend)
    other_reg, other_key = register(world, world.backend, "b")
    payload = {"incident_id": "x", "title": "t"}

    def count(tenant: str) -> int:
        return len([e for e in _repo(world, tenant).audit.list() if e.action == "security.webhook_signature_invalid"])
    for _ in range(5):
        assert hook(world, reg, key, payload, signature="sha256=" + "0" * 64).status_code == 401
    assert count("a") == 1
    assert hook(world, other_reg, other_key, payload, signature=None).status_code == 401
    assert count("b") == 1 and count("a") == 1
    world.clock.shift += timedelta(minutes=10)  # next window
    assert hook(world, reg, key, payload, signature=None).status_code == 401
    assert count("a") == 2


def test_bad_signatures_for_a_suspended_tenant_are_401_and_still_throttled(world) -> None:
    from dpe_store.models import TenantStatus
    reg, key = register(world, world.backend)
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], TenantStatus.suspended)
    for _ in range(3):
        assert hook(world, reg, key, {"incident_id": "x", "title": "t"}, signature=None).status_code == 401
    assert len([e for e in _repo(world).audit.list() if e.action == "security.webhook_signature_invalid"]) == 1
