"""Tenancy: the resolved tenant comes only from the credential (task 3.4)."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core_support import (
    BACKENDS,
    IDP_AUDIENCE,
    IDP_ISSUER_PREFIX,
    PROPERTY_SETTINGS,
    build_app,
    idp_claims,
    make_jwt,
    open_repo,
    unique_name,
)
from dpe.tenancy import Role

WRITERS = [Role.builder, Role.approver, Role.admin]


@pytest.fixture(scope="module", params=BACKENDS)
def world(request):
    with open_repo(request.param) as repo:
        harness = build_app(repo)
        tenants = [harness.add_tenant() for _ in range(3)]
        yield harness, tenants


def _count(harness, tenant_id: str) -> tuple[int, int]:
    ctx = harness.ctx(tenant_id)
    tenant_repo = harness.repo.for_tenant(ctx)
    return len(tenant_repo.workspaces.list()), len(tenant_repo.projects.list())


tenant_pair = st.tuples(st.integers(0, 2), st.integers(1, 2)).map(lambda t: (t[0], (t[0] + t[1]) % 3))
other_ids = st.text(st.characters(whitelist_categories=("Ll", "Nd")), min_size=1, max_size=12)


# Feature: dpe-multitenant-platform, Property 2: Tenant context comes only from the credential
@PROPERTY_SETTINGS
@given(pair=tenant_pair, role=st.sampled_from(list(Role)), noise=other_ids)
def test_me_returns_the_credential_tenant_and_ignores_other_tenant_values(world, pair, role, noise):
    harness, tenants = world
    own, other = tenants[pair[0]], tenants[pair[1]]
    client, headers = harness.client, harness.headers(own, role)

    me = client.get("/v1/me", headers=headers)
    assert me.status_code == 200
    assert (me.json()["tenant_id"], me.json()["role"]) == (own, role.value)
    assert me.json()["user_id"] == harness.user(own, role)

    # A header that names another tenant changes nothing.
    for name in ("X-Tenant", "X-Tenant-Id", "X-Dpe-Tenant", "Tenant-Id"):
        resp = client.get("/v1/me", headers={**headers, name: other})
        assert resp.status_code == 200 and resp.json()["tenant_id"] == own

    # A query tenant_id equal to the context is accepted, a different one is rejected on any route.
    assert client.get("/v1/me", params={"tenant_id": own}, headers=headers).json()["tenant_id"] == own
    for path in ("/v1/me", "/v1/workspaces", "/v1/projects", "/v1/usage", f"/v1/workspaces/{noise}"):
        resp = client.get(path, params={"tenant_id": other}, headers=headers)
        assert resp.status_code == 403 and resp.json() == {"detail": "tenant_mismatch"}, path

    # A path value is data, never scope: another tenant's id as a resource id is a plain 404.
    resp = client.get(f"/v1/workspaces/{other}", headers=headers)
    assert resp.status_code == 404


# Feature: dpe-multitenant-platform, Property 2: Tenant context comes only from the credential
@PROPERTY_SETTINGS
@given(pair=tenant_pair, role=st.sampled_from(WRITERS), noise=other_ids)
def test_body_tenant_id_that_differs_is_rejected_and_nothing_is_written(world, pair, role, noise):
    harness, tenants = world
    own, other = tenants[pair[0]], tenants[pair[1]]
    headers = harness.headers(own, role)
    before = (_count(harness, own), _count(harness, other))
    bodies = {
        "/v1/workspaces": {"name": f"w-{noise}", "tenant_id": other},
        "/v1/projects": {"name": f"p-{noise}", "tenant_id": other},
        "/v1/blueprints": {"project_id": noise, "environment_id": noise, "components": [], "tenant_id": other},
    }
    for path, body in bodies.items():
        resp = harness.client.post(path, json=body, headers=headers)
        assert resp.status_code == 403 and resp.json() == {"detail": "tenant_mismatch"}, path
    assert (_count(harness, own), _count(harness, other)) == before

    # The same body with the tenant's own id is accepted, and the record lands in the credential's tenant.
    resp = harness.client.post("/v1/workspaces", json={"name": f"w-{noise}", "tenant_id": own}, headers=headers)
    assert resp.status_code == 201 and resp.json()["tenant_id"] == own
    assert _count(harness, own)[0] == before[0][0] + 1
    assert _count(harness, other) == before[1]


# Feature: dpe-multitenant-platform, Property 2: Tenant context comes only from the credential
@PROPERTY_SETTINGS
@given(pair=tenant_pair, role=st.sampled_from(list(Role)), subject=other_ids)
def test_authenticators_carry_the_credential_tenant(world, pair, role, subject):
    harness, tenants = world
    own, other = tenants[pair[0]], tenants[pair[1]]

    ctx = harness.auth.authenticate(f"Bearer {harness.token(own, role)}")
    assert (ctx.tenant_id, ctx.role, ctx.user_id) == (own, role, harness.user(own, role))
    assert harness.tokens.authenticate(f"bearer {harness.token(own, role)}").tenant_id == own

    # OIDC: the tenant is the one that owns the verified issuer, whatever tenant ids the token names.
    issuer = f"{IDP_ISSUER_PREFIX}{unique_name('iss')}"
    mapping = {"unit-test-group": role.value}
    oidc_tenant = harness.repo.platform.tenants.create(unique_name("oidc"), {
        "oidc_issuer": issuer, "oidc_audience": IDP_AUDIENCE, "idp_group_roles": mapping})
    claims = idp_claims(issuer, subject, ["unit-test-group"], tenant_id=other, tid=other, dpe_tenant=own)
    ctx = harness.oidc.authenticate("Bearer " + make_jwt(claims))
    assert (ctx.tenant_id, ctx.role, ctx.user_id) == (oidc_tenant.id, role, subject)
    assert ctx.tenant_id not in {own, other}
