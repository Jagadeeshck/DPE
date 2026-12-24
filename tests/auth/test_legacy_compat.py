from __future__ import annotations

from auth_world import aw  # noqa: F401
from idp import Idp, bearer

from dpe.tenancy import DEFAULT_TENANT_ID, Role

GENERIC = {"code": "unauthorized", "message": "Invalid or missing credential"}


def _legacy_tenant(aw, idp, audience="legacy-aud"):
    settings = {"oidc_issuer": idp.issuer, "oidc_audience": audience, "idp_groups_claim": "roles",
                "idp_group_roles": {"dpe-admins": "admin", "dpe-ops": "builder", "bogus": "emperor"}}
    return aw.add_tenant("legacy", settings)


def test_tenant_oidc_settings_keep_working_without_a_stored_realm(aw):
    idp = Idp()
    idp.publish(aw.fetcher)
    tenant_id = _legacy_tenant(aw, idp)
    for groups, role in ((["dpe-ops"], Role.builder), (["dpe-ops", "dpe-admins"], Role.admin)):
        ctx = aw.chain.authenticate("Bearer " + idp.token("legacy-aud", subject="oidc-user", roles=groups))
        assert (ctx.tenant_id, ctx.user_id, ctx.role) == (tenant_id, "oidc-user", role)
    assert aw.chain.authenticate("Bearer " + idp.token("legacy-aud", roles="dpe-ops")).role == Role.builder  # one string
    me = aw.client.get("/v1/me", headers=bearer(idp.token("legacy-aud", subject="u2", roles=["dpe-admins"])))
    assert me.status_code == 200 and me.json()["tenant_id"] == tenant_id and me.json()["role"] == "admin"


def test_legacy_rejections_are_the_same_generic_401(aw):
    idp, other = Idp(), Idp()
    idp.publish(aw.fetcher)
    _legacy_tenant(aw, idp)
    cases = [
        idp.token("legacy-aud", roles=[]),                      # no mapped group
        idp.token("legacy-aud", roles=["bogus"]),               # group maps to an unknown role
        idp.token("legacy-aud", roles=["dpe-admins"], nonce="n"),  # id token
        idp.token("wrong-aud", roles=["dpe-admins"]),
        idp.token("legacy-aud", roles=["dpe-admins"], key_pem=other.pem),
        idp.token("legacy-aud", roles=["dpe-admins"], iat=1, exp=2),
    ]
    for token in cases:
        resp = aw.client.get("/v1/me", headers=bearer(token))
        assert resp.status_code == 401 and resp.json() == {"detail": GENERIC}


def test_injected_verifier_is_still_honoured(aw):
    from dpe_api.auth_realms.realms import RealmChainAuthenticator

    idp = Idp()
    _legacy_tenant(aw, idp)

    class Fixed:
        def verify(self, token, issuer, audience):
            assert (issuer, audience) == (idp.issuer, "legacy-aud")
            return {"sub": "from-verifier", "iss": issuer, "aud": audience, "roles": ["dpe-admins"]}

    chain = RealmChainAuthenticator(aw.repo, aw.services, verifier=Fixed())
    assert chain.authenticate("Bearer " + idp.token("legacy-aud")).user_id == "from-verifier"


def test_a_stored_realm_for_the_issuer_replaces_the_virtual_one(aw):
    idp = Idp()
    idp.publish(aw.fetcher)
    tenant_id = _legacy_tenant(aw, idp)
    repo = aw.repo.for_tenant(__import__("dpe_api.auth_realms.realms", fromlist=["system_ctx"]).system_ctx(
        aw.repo.platform.tenants.get(tenant_id)))
    repo.realms.create("oidc", "oidc-migrated", {"issuer": idp.issuer, "audience": "stored-aud"})
    token = idp.token("legacy-aud", roles=["dpe-admins"])
    assert aw.client.get("/v1/me", headers=bearer(token)).status_code == 401  # the stored realm covers the issuer


def test_static_and_hashed_api_tokens_and_legacy_env_behave_as_before(aw, monkeypatch):
    assert aw.client.get("/v1/me", headers=aw.headers("a", "viewer")).json()["role"] == "viewer"
    assert aw.client.get("/v1/me", headers={"Authorization": "Bearer a-nope"}).status_code == 401
    assert aw.client.get("/v1/me").status_code == 401
    monkeypatch.setenv("DPE_API_TOKEN", "dev-env-token-value")
    me = aw.client.get("/v1/me", headers={"Authorization": "Bearer dev-env-token-value"})
    assert me.status_code == 200 and me.json()["tenant_id"] == DEFAULT_TENANT_ID and me.json()["role"] == "admin"
    monkeypatch.delenv("DPE_API_TOKEN")
    monkeypatch.setenv("DPE_API_ALLOW_UNAUTHENTICATED_DEV", "true")
    assert aw.client.get("/v1/me").json()["user_id"] == "dev-user"
    assert aw.client.get("/v1/me", headers={"Authorization": "Bearer junk"}).status_code == 401
    monkeypatch.setenv("DPE_API_ALLOW_UNAUTHENTICATED_DEV", "false")
    assert aw.client.get("/v1/me").status_code == 401
