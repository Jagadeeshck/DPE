from __future__ import annotations

from incident_helpers import BACKEND, hook, incident_with_env, open_incident, propose, register, setup_env

MISSING = "00000000-0000-4000-8000-0000000000aa"


def _routes(ctx: dict, remediation_id: str) -> list[tuple[str, str]]:
    base = f"/v1/incidents/{ctx['incident']}"
    return [("get", base), ("post", f"{base}/analyze"), ("post", f"{base}/remediations"),
            ("get", f"{base}/remediations"), ("post", f"{base}/remediations/{remediation_id}/select"),
            ("post", f"{base}/evaluate-clearance")]


def test_cross_tenant_access_looks_exactly_like_a_missing_id(world) -> None:
    ctx = incident_with_env(world, world.backend)
    rid = propose(world, ctx)[0]["remediation_id"]
    for method, path in _routes(ctx, rid):
        other = getattr(world.client, method)(path, headers=world.headers("b"))
        missing = getattr(world.client, method)(path.replace(ctx["incident"], MISSING).replace(rid, MISSING),
                                                headers=world.headers("b"))
        assert other.status_code == 404 and other.json() == missing.json(), path
    # a remediation of another tenant is not reachable even through the owner's incident id with a wrong tenant
    mine = setup_env(world, "b")
    resp = world.client.post(f"/v1/environments/{ctx['env']}/day2-changes", headers=world.headers("b"),
                             json={"operation": "destroy"})
    missing_env = world.client.post(f"/v1/environments/{MISSING}/day2-changes", headers=world.headers("b"),
                                    json={"operation": "destroy"})
    assert resp.status_code == 404 and resp.json() == missing_env.json() and mine
    assert world.runner.calls == []


def test_cross_tenant_channel_delete_is_404(world) -> None:
    created = world.client.post("/v1/notification-channels", headers=world.headers("a"), json={
        "kind": "slack", "name": "ops",
        "secret_ref": {"backend": BACKEND, "name": f"dpe/tenants/{world.tenant_ids['a']}/n", "scope": world.tenant_ids["a"]}})
    other = world.client.delete(f"/v1/notification-channels/{created.json()['id']}", headers=world.headers("b"))
    missing = world.client.delete(f"/v1/notification-channels/{MISSING}", headers=world.headers("b"))
    assert other.status_code == 404 and other.json() == missing.json()
    assert world.client.get("/v1/notification-channels", headers=world.headers("b")).json() == []


def test_body_tenant_id_mismatch_is_403(world) -> None:
    ctx = incident_with_env(world, world.backend)
    rid = propose(world, ctx)[0]["remediation_id"]
    foreign = {"tenant_id": world.tenant_ids["b"]}
    base = f"/v1/incidents/{ctx['incident']}"
    for path in (f"{base}/remediations", f"{base}/remediations/{rid}/select", f"{base}/evaluate-clearance",
                 f"/v1/environments/{ctx['env']}/day2-changes"):
        body = {**foreign, "operation": "destroy"} if "day2" in path else foreign
        assert world.client.post(path, json=body, headers=world.headers("a")).status_code == 403, path
    assert world.client.get(f"{base}?tenant_id={world.tenant_ids['b']}", headers=world.headers("a")).status_code == 403
    assert world.runner.calls == []


def test_suspended_tenant_cannot_write_but_can_read(world) -> None:
    ctx = incident_with_env(world, world.backend)
    rid = propose(world, ctx)[0]["remediation_id"]
    world.client.post(f"/v1/tenants/{world.tenant_ids['a']}/suspend", headers=world.headers("default"))
    for method, path in _routes(ctx, rid):
        resp = getattr(world.client, method)(path, headers=world.headers("a"))
        if method == "get":
            assert resp.status_code == 200, path
        else:
            assert resp.status_code == 403 and resp.json() == {"detail": "tenant_suspended"}, path
    day2 = world.client.post(f"/v1/environments/{ctx['env']}/day2-changes", headers=world.headers("a"),
                             json={"operation": "destroy"})
    channel = world.client.post("/v1/notification-channels", headers=world.headers("a"), json={
        "kind": "slack", "name": "ops",
        "secret_ref": {"backend": BACKEND, "name": f"dpe/tenants/{world.tenant_ids['a']}/n", "scope": world.tenant_ids["a"]}})
    put = world.client.put("/v1/integrations/dataobs", headers=world.headers("a"), json={
        "secret_ref": {"backend": BACKEND, "name": f"dpe/tenants/{world.tenant_ids['a']}/n", "scope": world.tenant_ids["a"]}})
    assert day2.status_code == channel.status_code == put.status_code == 403
    assert world.client.get("/v1/incidents", headers=world.headers("a")).status_code == 200
    assert world.runner.calls == []


def test_webhook_tenant_comes_only_from_the_registration(world) -> None:
    reg_a, key_a = register(world, world.backend, "a")
    reg_b, key_b = register(world, world.backend, "b")
    # a payload that names tenant a, signed correctly for tenant b's registration, is refused
    refused = hook(world, reg_b, key_b, {"incident_id": "x", "title": "t", "tenant_id": world.tenant_ids["a"]})
    assert refused.status_code == 403
    open_incident(world, reg_b, key_b, ref="only-b")
    assert world.client.get("/v1/incidents", headers=world.headers("a")).json() == []
    assert len(world.client.get("/v1/incidents", headers=world.headers("b")).json()) == 1
    # the same source_ref in two tenants is two incidents
    open_incident(world, reg_a, key_a, ref="only-b")
    assert len(world.client.get("/v1/incidents", headers=world.headers("a")).json()) == 1
