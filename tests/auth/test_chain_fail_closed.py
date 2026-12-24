from __future__ import annotations

import pytest
from auth_world import aw  # noqa: F401
from idp import Idp, bearer

from dpe.tenancy import Role
from dpe_api.authn import AuthenticationError, ChainAuthenticator, FailClosedError, hash_token

GENERIC = {"code": "unauthorized", "message": "Invalid or missing credential"}


class Succeeds:
    called = 0

    def authenticate(self, authorization):
        Succeeds.called += 1
        from dpe.tenancy import TenantContext

        return TenantContext(tenant_id="t", user_id="stub", role=Role.admin)


def _realm(aw, tenant, idp, audience, name="corp", **config):
    return aw.tctx(tenant).realms.create(
        "oidc", name, {"issuer": idp.issuer, "audience": audience, "groups_claim": "groups", **config})


def _map(aw, tenant, name, role, realm):
    aw.tctx(tenant).role_mappings.create(name, [role], {"field": {"name": "realm", "equals": realm}})


def test_fail_closed_error_is_an_authentication_error_and_stops_the_chain():
    Succeeds.called = 0

    class Raises:
        def authenticate(self, authorization):
            raise FailClosedError()

    with pytest.raises(FailClosedError):
        ChainAuthenticator([Raises(), Succeeds()]).authenticate("Bearer x")
    assert Succeeds.called == 0
    assert issubclass(FailClosedError, AuthenticationError)

    class Plain:
        def authenticate(self, authorization):
            raise AuthenticationError()

    assert ChainAuthenticator([Plain(), Succeeds()]).authenticate("Bearer x").user_id == "stub"


def test_recognised_but_invalid_stops_chain_and_unrecognised_continues(aw):
    aw.new_tenant("ta")
    idp, other = Idp(), Idp()
    idp.publish(aw.fetcher)
    _realm(aw, "ta", idp, "aud-a")
    _map(aw, "ta", "m", "admin", "corp")
    Succeeds.called = 0
    chain = ChainAuthenticator([aw.chain, Succeeds()])
    good = idp.token("aud-a")
    assert chain.authenticate(f"Bearer {good}").role == Role.admin and Succeeds.called == 0
    forged = idp.token("aud-a", key_pem=other.pem)  # right issuer and audience, wrong signature
    with pytest.raises(FailClosedError):
        chain.authenticate(f"Bearer {forged}")
    assert Succeeds.called == 0
    unknown = other.token("aud-zzz")  # no realm recognises it: the chain goes on
    assert chain.authenticate(f"Bearer {unknown}").user_id == "stub" and Succeeds.called == 1


def test_forged_and_unknown_credentials_get_the_same_401(aw):
    aw.new_tenant("ta")
    idp, other = Idp(), Idp()
    idp.publish(aw.fetcher)
    _realm(aw, "ta", idp, "aud-a")
    _map(aw, "ta", "m", "admin", "corp")
    forged = aw.client.get("/v1/me", headers=bearer(idp.token("aud-a", key_pem=other.pem)))
    unknown = aw.client.get("/v1/me", headers=bearer(other.token("aud-q")))
    junk = aw.client.get("/v1/me", headers=bearer("not-a-token"))
    nothing = aw.client.get("/v1/me")
    for resp in (forged, unknown, junk, nothing):
        assert resp.status_code == 401 and resp.json() == {"detail": GENERIC}


def test_valid_token_without_a_mapped_role_fails_closed(aw):
    aw.new_tenant("ta")
    idp = Idp()
    idp.publish(aw.fetcher)
    _realm(aw, "ta", idp, "aud-a")
    assert aw.client.get("/v1/me", headers=bearer(idp.token("aud-a"))).status_code == 401


def test_order_decides_which_realm_handles_the_token(aw):
    aw.new_tenant("ta")
    idp = Idp()
    idp.publish(aw.fetcher)
    r1 = _realm(aw, "ta", idp, "aud-1", name="first")
    r2 = _realm(aw, "ta", idp, "aud-2", name="second")
    _map(aw, "ta", "m1", "viewer", "first")
    _map(aw, "ta", "m2", "admin", "second")
    token = idp.token(["aud-2", "aud-1"])
    assert aw.chain.authenticate(f"Bearer {token}").role == Role.viewer
    assert aw.tctx("ta").realms.reorder([r2.id, r1.id])
    assert aw.chain.authenticate(f"Bearer {token}").role == Role.admin


def test_disabled_realm_is_skipped_with_the_generic_401(aw):
    aw.new_tenant("ta")
    idp = Idp()
    idp.publish(aw.fetcher)
    realm = _realm(aw, "ta", idp, "aud-a")
    _map(aw, "ta", "m", "admin", "corp")
    assert aw.client.get("/v1/me", headers=bearer(idp.token("aud-a"))).status_code == 200
    aw.tctx("ta").realms.update(realm.id, enabled=False)
    with pytest.raises(AuthenticationError) as caught:
        aw.chain.authenticate("Bearer " + idp.token("aud-a"))
    assert not isinstance(caught.value, FailClosedError)
    assert aw.client.get("/v1/me", headers=bearer(idp.token("aud-a"))).json() == {"detail": GENERIC}


def test_id_tokens_are_rejected_and_api_tokens_still_win_first(aw):
    aw.new_tenant("ta")
    idp = Idp()
    idp.publish(aw.fetcher)
    _realm(aw, "ta", idp, "aud-a")
    _map(aw, "ta", "m", "admin", "corp")
    assert aw.client.get("/v1/me", headers=bearer(idp.token("aud-a", nonce="n-1"))).status_code == 401
    assert aw.client.get("/v1/me", headers=bearer(idp.token("aud-a", token_use="id"))).status_code == 401
    me = aw.client.get("/v1/me", headers=aw.headers("a", "viewer"))
    assert me.status_code == 200 and me.json()["tenant_id"] == aw.tenant_ids["a"]
    assert hash_token("a-viewer")  # static API tokens keep the hashed path
