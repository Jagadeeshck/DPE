from __future__ import annotations

import json

from dpe_api.incidents.signature import sign, verify
from incident_helpers import BACKEND, admin_ctx, hook, open_incident, register, setup_env


def _incidents(world, tenant: str):
    return world.repo.for_tenant(admin_ctx(world, tenant)).incidents.list()


def _audit(world, tenant: str, action: str):
    return [e for e in world.repo.for_tenant(admin_ctx(world, tenant)).audit.list() if e.action == action]


def test_valid_signed_webhook_creates_incident_for_registered_tenant_only(world) -> None:
    reg, key = register(world, world.backend, "a")
    body = open_incident(world, reg, key)
    assert body["state"] == "open" and body["source_ref"] == "inc-1" and body["severity"] == "high"
    assert len(_incidents(world, "a")) == 1 and _incidents(world, "b") == []
    actor = world.repo.for_tenant(admin_ctx(world, "a")).audit.list("incident")[-1]
    assert actor.actor_type.value == "system"


def test_bad_signature_is_401_with_one_security_event_and_no_incident(world) -> None:
    reg, key = register(world, world.backend)
    payload = {"incident_id": "inc-1", "title": "t", "severity": "low"}
    bad = hook(world, reg, key, payload, signature="sha256=" + "0" * 64)
    missing = hook(world, reg, key, payload, signature=None)
    unknown = hook(world, "00000000-0000-4000-8000-0000000000ff", key, payload)
    assert bad.status_code == missing.status_code == unknown.status_code == 401
    assert bad.json() == missing.json() == unknown.json()
    assert _incidents(world, "a") == []
    events = _audit(world, "a", "security.webhook_signature_invalid")
    # bad and missing signatures for a known registration share one throttle window: one event, not two
    assert len(events) == 1
    assert all(e.metadata == {} for e in events)


def test_signature_made_with_another_key_is_rejected(world) -> None:
    reg, key = register(world, world.backend)
    body = json.dumps({"incident_id": "x", "title": "t"}).encode()
    resp = world.client.post("/v1/hooks/dataobs/incidents", content=body, headers={
        "X-DPE-Registration": reg, "X-DPE-Signature": sign(b"another-key", body)})
    assert resp.status_code == 401 and _incidents(world, "a") == []


def test_unresolvable_secret_gives_the_same_401(world) -> None:
    reg, key = register(world, world.backend)
    world.backend.values.clear()
    resp = hook(world, reg, key, {"incident_id": "inc-1", "title": "t"})
    assert resp.status_code == 401 and resp.json() == hook(world, None, key, {}).json()


def test_replay_does_not_duplicate(world) -> None:
    reg, key = register(world, world.backend)
    first = open_incident(world, reg, key)
    second = open_incident(world, reg, key)
    assert first["id"] == second["id"] and len(_incidents(world, "a")) == 1
    assert len(_audit(world, "a", "incident.opened")) == 1


def test_body_tenant_id_is_never_the_scope(world) -> None:
    reg_a, key_a = register(world, world.backend, "a")
    reg_b, key_b = register(world, world.backend, "b")
    resp = hook(world, reg_b, key_b, {"incident_id": "inc-1", "title": "t", "tenant_id": world.tenant_ids["a"]})
    assert resp.status_code == 403
    assert _incidents(world, "a") == [] and _incidents(world, "b") == []
    ok = hook(world, reg_b, key_b, {"incident_id": "inc-1", "title": "t", "tenant_id": world.tenant_ids["b"]})
    assert ok.status_code == 202 and len(_incidents(world, "b")) == 1 and _incidents(world, "a") == []
    # tenant b's key does not work on tenant a's registration
    assert hook(world, reg_a, key_b, {"incident_id": "inc-2", "title": "t"}).status_code == 401


def test_oversized_body_is_413(world) -> None:
    reg, key = register(world, world.backend)
    resp = hook(world, reg, key, {"incident_id": "inc-1", "title": "t", "pad": "x" * (256 * 1024)})
    assert resp.status_code == 413 and _incidents(world, "a") == []


def test_invalid_payload_is_422_without_echo(world) -> None:
    reg, key = register(world, world.backend)
    resp = hook(world, reg, key, {"incident_id": "", "title": "echo-me-not", "severity": "urgent"})
    assert resp.status_code == 422 and "echo-me-not" not in resp.text


def test_environment_is_stored_only_when_it_belongs_to_the_tenant(world) -> None:
    mine = setup_env(world, "a")
    theirs = setup_env(world, "b")
    reg, key = register(world, world.backend)
    assert open_incident(world, reg, key, ref="i1", environment_id=mine["env"])["environment_id"] == mine["env"]
    other = open_incident(world, reg, key, ref="i2", environment_id=theirs["env"])
    assert other["environment_id"] is None and theirs["env"] not in json.dumps(other)


def test_suspended_tenant_webhook_is_refused(world) -> None:
    reg, key = register(world, world.backend)
    world.client.post(f"/v1/tenants/{world.tenant_ids['a']}/suspend", headers=world.headers("default"))
    assert hook(world, reg, key, {"incident_id": "inc-1", "title": "t"}).status_code == 403
    bad = hook(world, reg, key, {"incident_id": "inc-1", "title": "t"}, signature="sha256=00")
    assert bad.status_code == 401
    assert _incidents(world, "a") == []


def test_registration_route_checks_scope_and_keeps_the_id(world) -> None:
    reg, _ = register(world, world.backend)
    again = world.client.put("/v1/integrations/dataobs", headers=world.headers("a"), json={
        "secret_ref": {"backend": BACKEND, "name": f"dpe/tenants/{world.tenant_ids['a']}/other", "scope": world.tenant_ids["a"]}})
    assert again.json()["registration_id"] == reg
    foreign = world.client.put("/v1/integrations/dataobs", headers=world.headers("a"), json={
        "secret_ref": {"backend": BACKEND, "name": "n", "scope": world.tenant_ids["b"]}})
    assert foreign.status_code == 403
    mismatch = world.client.put("/v1/integrations/dataobs", headers=world.headers("a"), json={
        "tenant_id": world.tenant_ids["b"],
        "secret_ref": {"backend": BACKEND, "name": f"dpe/tenants/{world.tenant_ids['a']}/n", "scope": world.tenant_ids["a"]}})
    assert mismatch.status_code == 403
    viewer = world.client.put("/v1/integrations/dataobs", headers=world.headers("a", "viewer"), json={
        "secret_ref": {"backend": BACKEND, "name": f"dpe/tenants/{world.tenant_ids['a']}/n", "scope": world.tenant_ids["a"]}})
    assert viewer.status_code == 403


def test_signature_helpers() -> None:
    sig = sign(b"k", b"body")
    assert verify(b"k", b"body", sig)
    assert not verify(b"k", b"body2", sig) and not verify(b"k", b"body", None) and not verify(b"", b"b", sig)
    assert not verify(b"k", b"body", sig.removeprefix("sha256="))
