"""Audit metadata must not depend on secrets another tenant resolved (guess-confirmation oracle)."""
from __future__ import annotations

from dpe.secrets import SecretResolver
from dpe_api.dependencies import get_connection_verifier
from dpe_api.routes_connections import DefaultConnectionVerifier

ENV_NAME = "DPE_TEST_ORACLE_SECRET"
SECRET = "unit-test-oracle-value-4711"


def _create(world, tenant: str, name: str, secret_ref: dict) -> dict:
    body = {"provider_id": "aws", "name": name, "secret_ref": secret_ref}
    resp = world.client.post("/v1/connections", json=body, headers=world.headers(tenant))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _created_events(world, tenant: str) -> list[dict]:
    events = world.client.get("/v1/audit/events", headers=world.headers(tenant)).json()
    return [e for e in events if e["action"] == "connection.created"]


def test_another_tenants_resolved_secret_does_not_mask_my_audit_event(world, monkeypatch) -> None:
    monkeypatch.setenv(ENV_NAME, SECRET)
    resolver = SecretResolver({}, dev_mode=True)
    world.client.app.dependency_overrides[get_connection_verifier] = lambda: DefaultConnectionVerifier(resolver)
    ref_a = {"backend": "env", "name": ENV_NAME, "scope": world.tenant_ids["a"]}
    conn_a = _create(world, "a", "conn-a", ref_a)
    # Tenant A's secret is resolved (twice, as a long-lived process would see it).
    for _ in range(2):
        verified = world.client.post(f"/v1/connections/{conn_a['id']}/verify", headers=world.headers("a"))
        assert verified.json()["status"] == "active"
    ref_b = {"backend": "aws-secretsmanager", "name": f"dpe/tenants/{world.tenant_ids['b']}/conn",
             "scope": world.tenant_ids["b"]}
    _create(world, "b", SECRET, ref_b)
    _create(world, "b", "an ordinary name", ref_b)
    events = {e["metadata"].get("name"): e for e in _created_events(world, "b")}
    assert SECRET in events, "tenant B's own audit event must show its own text unmasked"
    assert "[REDACTED]" not in str(events[SECRET]["metadata"])
    assert "an ordinary name" in events
    assert SECRET not in str(_created_events(world, "a"))
