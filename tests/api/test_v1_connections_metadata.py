from __future__ import annotations
import pytest

SECRET = "unit-test-placeholder-value"


@pytest.mark.parametrize("key", ["password", "api_token", "client_secret", "private_key", "Secret"])
def test_connection_metadata_with_a_secret_key_is_rejected(world, key) -> None:
    ref = {"backend": "aws-secretsmanager", "name": "dpe/conn", "scope": world.tenant_ids["a"]}
    body = {"provider_id": "aws", "name": "conn", "secret_ref": ref, "metadata": {key: SECRET}}
    resp = world.client.post("/v1/connections", json=body, headers=world.headers("a"))
    assert resp.status_code == 422 and resp.json()["detail"]["rule_id"] == "PLAINTEXT_SECRET"
    assert SECRET not in resp.text
    assert world.client.get("/v1/connections", headers=world.headers("a")).json() == []


def test_connection_metadata_without_secret_keys_is_stored(world) -> None:
    ref = {"backend": "aws-secretsmanager", "name": "dpe/conn", "scope": world.tenant_ids["a"]}
    body = {"provider_id": "aws", "name": "conn", "secret_ref": ref, "metadata": {"region": "eu-west-1"}}
    resp = world.client.post("/v1/connections", json=body, headers=world.headers("a"))
    assert resp.status_code == 201 and resp.json()["metadata"] == {"region": "eu-west-1"}
