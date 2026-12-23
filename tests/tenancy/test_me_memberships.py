from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from dpe.tenancy import DEFAULT_TENANT_ID, Role, TenantStatus
from dpe_api.app import create_app
from dpe_api.authn import TokenAuthenticator, hash_token
from dpe_api.dependencies import get_authenticator, get_repository
from dpe_store import InMemoryRepository

FIELDS = {"tenant_id", "name", "role", "tenant_status", "oidc_issuer", "oidc_client_id"}


@pytest.fixture
def world():
    repo = InMemoryRepository()
    repo.platform.tenants.create("default", tenant_id=DEFAULT_TENANT_ID)
    acme = repo.platform.tenants.create("acme", {"oidc_issuer": "https://idp.acme.example", "oidc_client_id": "acme-web"})
    globex = repo.platform.tenants.create("globex", {})
    other = repo.platform.tenants.create("other", {"oidc_issuer": "https://idp.other.example"})
    user = repo.platform.users.create("alice@example.test", idp_subject="sub-alice")
    stranger = repo.platform.users.create("bob@example.test", idp_subject="sub-bob")
    repo.platform.users.add_membership(acme.id, user.id, Role.admin)
    repo.platform.users.add_membership(globex.id, user.id, Role.viewer)
    repo.platform.users.add_membership(other.id, stranger.id, Role.admin)
    auth = TokenAuthenticator(repo)
    auth.add_hashed_token(hash_token("tok-id"), acme.id, user.id, Role.admin)
    auth.add_hashed_token(hash_token("tok-sub"), acme.id, "sub-alice", Role.admin)
    auth.add_hashed_token(hash_token("tok-none"), acme.id, "no-such-user", Role.builder)
    app = create_app()
    app.dependency_overrides[get_repository] = lambda: repo
    app.dependency_overrides[get_authenticator] = lambda: auth
    return repo, TestClient(app), acme, globex, other


def _me(client, token):
    r = client.get("/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    return r.json()


@pytest.mark.parametrize("token", ["tok-id", "tok-sub"])
def test_me_lists_memberships_from_repository(world, token):
    _, client, acme, globex, other = world
    body = _me(client, token)
    ids = [m["tenant_id"] for m in body["memberships"]]
    assert ids[0] == acme.id and set(ids) == {acme.id, globex.id}
    assert all(set(m) == FIELDS for m in body["memberships"])
    first = body["memberships"][0]
    assert first["oidc_issuer"] == "https://idp.acme.example" and first["oidc_client_id"] == "acme-web"
    second = body["memberships"][1]
    assert second["oidc_issuer"] is None and second["oidc_client_id"] is None and second["role"] == "viewer"


def test_me_does_not_leak_other_users_tenants(world):
    _, client, _, _, other = world
    assert other.id not in {m["tenant_id"] for m in _me(client, "tok-id")["memberships"]}


def test_me_without_membership_rows_returns_active_tenant_only(world):
    _, client, acme, _, _ = world
    body = _me(client, "tok-none")
    assert [m["tenant_id"] for m in body["memberships"]] == [acme.id]
    assert body["memberships"][0]["role"] == "builder"


def test_me_ignores_query_tenant_id_and_mismatch_is_403(world):
    _, client, acme, globex, _ = world
    h = {"Authorization": "Bearer tok-id"}
    assert client.get(f"/v1/me?tenant_id={acme.id}", headers=h).json()["tenant_id"] == acme.id
    assert client.get(f"/v1/me?tenant_id={globex.id}", headers=h).status_code == 403


def test_suspended_tenant_still_read_only_and_membership_status_live(world):
    repo, client, acme, globex, _ = world
    repo.platform.tenants.set_status(globex.id, TenantStatus.suspended)
    statuses = {m["tenant_id"]: m["tenant_status"] for m in _me(client, "tok-id")["memberships"]}
    assert statuses == {acme.id: "active", globex.id: "suspended"}
    repo.platform.tenants.set_status(acme.id, TenantStatus.suspended)
    h = {"Authorization": "Bearer tok-id"}
    assert client.get("/v1/me", headers=h).status_code == 200
    assert client.post("/v1/workspaces", json={"name": "w"}, headers=h).status_code == 403
