"""Local roles never reach external identities; identity rules need a realm; legacy (issuer, audience) uniqueness."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from auth_world import aw  # noqa: F401
from idp import Idp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "properties"))

from dpe.tenancy import Role  # noqa: E402
from dpe_api.authn import FailClosedError  # noqa: E402
from dpe_api.auth_realms.realms import external_facts  # noqa: E402
from dpe_api.auth_realms.role_mapping import local_user_rules, requires_realm, resolve_roles  # noqa: E402

from core_support import PROPERTY_SETTINGS  # noqa: E402


def _external_realms(aw, h):
    """An oidc realm and a jwt realm of the caller's tenant, each with its IdP and audience."""
    made = []
    for kind in ("oidc", "jwt"):
        idp = Idp()
        config = {"issuer": idp.issuer, "audience": f"aud-{kind}"}
        if kind == "jwt":
            config.update(sub_pattern="*", keys=[idp.jwk])
        else:
            idp.publish(aw.fetcher)
        resp = aw.client.post("/v1/auth/realms", json={"type": kind, "name": f"ext-{kind}", "config": config},
                              headers=h)
        assert resp.status_code == 201, resp.text
        made.append((idp, f"aud-{kind}"))
    return made


def test_external_identity_named_like_a_local_admin_gets_no_local_role(aw):
    aw.new_tenant("ta")
    admin, password = aw.make_user("ta", username="admin", role="admin")
    h = aw.bearer(aw.full_login("ta", admin.username, password))
    for idp, audience in _external_realms(aw, h):
        for subject in ("admin", admin.id):  # the user name, and even the local user id as sub
            token = idp.token(audience, subject=subject, preferred_username=admin.username, email=admin.email,
                              email_verified=True)
            with pytest.raises(FailClosedError):
                aw.chain.authenticate("Bearer " + token)
    assert aw.client.get("/v1/me", headers=h).json()["role"] == "admin"  # the local admin keeps the role


def test_an_explicit_realm_mapping_still_grants_an_external_identity(aw):
    idp = Idp()
    idp.publish(aw.fetcher)
    h = aw.headers("a")
    aw.client.post("/v1/auth/realms", json={"type": "oidc", "name": "corp", "config": {
        "issuer": idp.issuer, "audience": "aud-o"}}, headers=h)
    resp = aw.client.post("/v1/auth/role-mappings", headers=h, json={
        "name": "corp-alice", "roles": ["builder"],
        "rules": {"all": [{"field": {"name": "realm", "equals": "corp"}},
                          {"field": {"name": "username", "equals": "alice"}}]}})
    assert resp.status_code == 201, resp.text
    ctx = aw.chain.authenticate("Bearer " + idp.token("aud-o", subject="x", preferred_username="alice"))
    assert ctx.role == Role.builder


@pytest.mark.parametrize("rules", [
    {"field": {"name": "username", "equals": "admin"}},
    {"field": {"name": "email", "glob": "*@corp.test"}},
    {"field": {"name": "subject", "equals": "u-1"}},
    {"field": {"name": "claims.preferred_username", "equals": "admin"}},
    {"any": [{"field": {"name": "realm", "equals": "corp"}}, {"field": {"name": "username", "equals": "a"}}]},
    {"all": [{"except": {"field": {"name": "realm", "equals": "x"}}}, {"field": {"name": "email", "equals": "a"}}]},
])
def test_identity_rules_without_a_realm_condition_are_refused(aw, rules):
    h = aw.headers("a")
    for method, path in (("post", "/v1/auth/role-mappings"),):
        resp = aw.client.request(method, path, headers=h, json={"name": "m", "roles": ["admin"], "rules": rules})
        assert resp.status_code == 422 and resp.json()["detail"]["code"] == "mapping_requires_realm"
    ok = aw.client.post("/v1/auth/role-mappings", headers=h, json={"name": "ok", "roles": ["viewer"], "rules": {
        "field": {"name": "claims.groups", "any_of": ["g"]}}})
    assert ok.status_code == 201
    update = aw.client.put(f"/v1/auth/role-mappings/{ok.json()['id']}", headers=h, json={"rules": rules})
    assert update.status_code == 422 and update.json()["detail"]["code"] == "mapping_requires_realm"


def test_a_stored_identity_rule_without_a_realm_condition_grants_nothing(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta", role=None)
    aw.tctx("ta").role_mappings.create("legacy-style", ["admin"],
                                       {"field": {"name": "username", "equals": user.username}})
    assert aw.login("ta", user.username, password).status_code == 401


def test_two_tenants_cannot_share_an_issuer_audience_pair_through_legacy_settings(aw):
    idp = Idp()
    aw.new_tenant("legacy", {"oidc_issuer": idp.issuer, "oidc_audience": "legacy-aud"})
    squat = aw.client.post("/v1/auth/realms", headers=aw.headers("a"), json={
        "type": "oidc", "name": "squat", "config": {"issuer": idp.issuer, "audience": "legacy-aud"}})
    assert squat.status_code == 409 and squat.json()["detail"]["code"] == "conflict"
    other = aw.client.post("/v1/auth/realms", headers=aw.headers("a"), json={
        "type": "oidc", "name": "fine", "config": {"issuer": idp.issuer, "audience": "different-aud"}})
    assert other.status_code == 201
    # two tenants whose settings name the same pair: the token reaches neither
    aw.new_tenant("legacy-twin", {"oidc_issuer": idp.issuer, "oidc_audience": "legacy-aud"})
    idp.publish(aw.fetcher)
    with pytest.raises(FailClosedError):
        aw.chain.authenticate("Bearer " + idp.token("legacy-aud", subject="s", roles=["x"]))


def test_unverified_email_is_not_a_fact():
    claims = {"sub": "s", "email": "boss@corp.test"}
    assert external_facts("r", "rid", claims)["email"] == ""
    assert external_facts("r", "rid", {**claims, "email_verified": False})["email"] == ""
    assert external_facts("r", "rid", {**claims, "email_verified": True})["email"] == "boss@corp.test"
    assert external_facts("r", "rid", {**claims, "email_verified": "true"})["email"] == "boss@corp.test"


# Feature: dpe-multitenant-platform, Property 49: Local roles never reach another realm's identities
names = st.text(alphabet="abcdefgh-", min_size=1, max_size=6)
role_names = st.sampled_from(["viewer", "builder", "approver", "admin"])
other_rule = st.one_of(
    st.builds(lambda g: {"field": {"name": "claims.groups", "any_of": [g]}}, names),
    st.builds(lambda r: {"field": {"name": "realm", "equals": r}}, names),
    st.builds(lambda r, u: {"all": [{"field": {"name": "realm_id", "equals": r}},
                                    {"field": {"name": "username", "equals": u}}]}, names, names),
    st.builds(lambda u: {"field": {"name": "username", "equals": u}}, names),  # unscoped: always ignored
)


@PROPERTY_SETTINGS
@given(
    local_users=st.lists(st.tuples(names, names, role_names), min_size=1, max_size=5),
    others=st.lists(st.tuples(other_rule, role_names), max_size=5),
    realm=names,
    realm_id=names,
    pick=st.integers(min_value=0, max_value=4),
    groups=st.lists(names, max_size=3),
)
def test_roles_depend_only_on_realm_subject_and_claims(local_users, others, realm, realm_id, pick, groups):
    native_id = "native-" + realm_id  # never equal to the external realm id
    local_mappings = [{"name": f"local:{u}", "enabled": True, "roles": [role],
                       "rules": local_user_rules(native_id, f"uid-{uid}")} for u, uid, role in local_users]
    other_mappings = [{"name": f"m{i}", "enabled": True, "roles": [role], "rules": rules}
                      for i, (rules, role) in enumerate(others)]
    username, uid, _ = local_users[pick % len(local_users)]
    # an external identity that copies a local user's name, email and even id as its subject
    facts = external_facts(realm, realm_id, {"sub": f"uid-{uid}", "preferred_username": username,
                                             "email": f"{username}@x.test", "email_verified": True,
                                             "groups": groups})
    with_locals = resolve_roles(local_mappings + other_mappings, facts)
    without = resolve_roles(other_mappings, facts)
    assert with_locals == without
    assert all(not requires_realm(m["rules"]) for m in local_mappings)


def test_a_new_tenant_cannot_take_a_bound_issuer_audience_pair(aw):
    from dpe.tenancy import DEFAULT_TENANT_ID
    from dpe.tenancy import Role as R
    from dpe_api.authn import hash_token

    aw.tokens.add_hashed_token(hash_token("default-admin"), DEFAULT_TENANT_ID, "default-admin", R.admin)
    h = aw.headers("default")
    idp = Idp()
    aw.client.post("/v1/auth/realms", headers=aw.headers("a"), json={
        "type": "oidc", "name": "bound", "config": {"issuer": idp.issuer, "audience": "bound-aud"}})
    aw.new_tenant("legacy", {"oidc_issuer": idp.issuer, "oidc_audience": "legacy-aud"})
    for audience in ("bound-aud", "legacy-aud"):
        resp = aw.client.post("/v1/tenants", headers=h, json={"name": f"t-{audience}", "settings": {
            "oidc_issuer": idp.issuer, "oidc_audience": audience}})
        assert resp.status_code == 409 and resp.json()["detail"]["code"] == "conflict"
    assert aw.client.post("/v1/tenants", headers=h, json={"name": "t-free", "settings": {
        "oidc_issuer": idp.issuer, "oidc_audience": "free-aud"}}).status_code == 201
