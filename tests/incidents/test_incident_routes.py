from __future__ import annotations

from incident_helpers import admin_ctx, incident_with_env, open_incident, propose, register, setup_env


def test_list_and_detail(world) -> None:
    reg, key = register(world, world.backend)
    first = open_incident(world, reg, key, ref="i1")
    open_incident(world, reg, key, ref="i2")
    listed = world.client.get("/v1/incidents", headers=world.headers("a", "viewer"))
    assert listed.status_code == 200 and len(listed.json()) == 2
    assert world.client.get("/v1/incidents?state=cleared", headers=world.headers("a")).json() == []
    assert world.client.get("/v1/incidents?state=bogus", headers=world.headers("a")).status_code == 422
    detail = world.client.get(f"/v1/incidents/{first['id']}", headers=world.headers("a")).json()
    assert detail["id"] == first["id"] and detail["remediations"] == []
    assert world.client.get("/v1/incidents", headers=world.headers("b")).json() == []


def test_analyze_with_degraded_gateway_invents_nothing(world) -> None:
    ctx = incident_with_env(world, world.backend)
    resp = world.client.post(f"/v1/incidents/{ctx['incident']}/analyze", headers=world.headers("a"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["observability_status"] == "degraded" and body["output"]["causes"] == []


def test_analyze_cites_gateway_evidence(world) -> None:
    ctx = incident_with_env(world, world.backend)
    world.gateway.set_health("res-1", "unhealthy")
    body = world.client.post(f"/v1/incidents/{ctx['incident']}/analyze", headers=world.headers("a")).json()
    assert body["observability_status"] == "ok"
    causes = body["output"]["causes"]
    assert causes and all(c["evidence"] for c in causes)
    assert causes[0]["evidence"][0]["metric"] == "cpu_saturation"


def test_healthy_resource_gives_no_causes(world) -> None:
    ctx = incident_with_env(world, world.backend)
    world.gateway.set_health("res-1", "healthy")
    body = world.client.post(f"/v1/incidents/{ctx['incident']}/analyze", headers=world.headers("a")).json()
    assert body["output"]["causes"] == []


def test_viewer_cannot_analyze(world) -> None:
    ctx = incident_with_env(world, world.backend)
    resp = world.client.post(f"/v1/incidents/{ctx['incident']}/analyze", headers=world.headers("a", "viewer"))
    assert resp.status_code == 403


def test_proposals_are_stored_idempotently_and_never_applied(world) -> None:
    ctx = incident_with_env(world, world.backend)
    first = propose(world, ctx)
    second = propose(world, ctx)
    assert len(first) == 1 and first[0]["remediation_id"] == second[0]["remediation_id"]
    assert first[0]["state"] == "proposed" and first[0]["base_blueprint_version"] == 1
    assert first[0]["blueprint_diff"] == {"update": {"broker": {"node_count": {"from": 3, "to": 4}}}}
    listed = world.client.get(f"/v1/incidents/{ctx['incident']}/remediations", headers=world.headers("a")).json()
    assert [r["remediation_id"] for r in listed] == [first[0]["remediation_id"]]
    assert world.runner.calls == []
    assert world.repo.for_tenant(admin_ctx(world, "a")).runs.list() == []


def test_no_evidence_means_no_proposals(world) -> None:
    ctx = incident_with_env(world, world.backend)
    resp = world.client.post(f"/v1/incidents/{ctx['incident']}/remediations", headers=world.headers("a"))
    assert resp.status_code == 200 and resp.json() == []


def test_environment_required_then_supplied_in_body(world) -> None:
    ids = setup_env(world, "a")
    reg, key = register(world, world.backend)
    incident = open_incident(world, reg, key)
    world.gateway.set_health("res-1", "unhealthy")
    url = f"/v1/incidents/{incident['id']}/remediations"
    missing = world.client.post(url, headers=world.headers("a"))
    assert missing.status_code == 422 and missing.json()["detail"]["code"] == "environment_required"
    supplied = world.client.post(url, headers=world.headers("a"), json={"environment_id": ids["env"]})
    assert supplied.status_code == 200 and len(supplied.json()) == 1
    foreign = setup_env(world, "b")
    other = world.client.post(url, headers=world.headers("a"), json={"environment_id": foreign["env"]})
    assert other.status_code == 404


def test_agent_call_quota_is_checked_before_the_agent_runs(world) -> None:
    ctx = incident_with_env(world, world.backend)
    world.repo.for_tenant(admin_ctx(world, "a")).quotas.set("agent_calls", 0)
    resp = world.client.post(f"/v1/incidents/{ctx['incident']}/analyze", headers=world.headers("a"))
    assert resp.status_code == 429
    assert world.repo.for_tenant(admin_ctx(world, "a")).agent_tasks.list() == []
