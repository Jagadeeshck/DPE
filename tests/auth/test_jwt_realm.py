from __future__ import annotations

import time

import pytest
from auth_world import aw  # noqa: F401
from idp import Idp, bearer

from dpe.tenancy import Role
from dpe_api.authn import FailClosedError


def _create(aw, idp, **config):
    body = {"type": "jwt", "name": "ci", "config": {"issuer": idp.issuer, "audience": "aud-ci", "sub_pattern": "svc-*",
                                                    "keys": [idp.jwk], **config}}
    resp = aw.client.post("/v1/auth/realms", json=body, headers=aw.headers("a"))
    assert resp.status_code == 201, resp.text
    aw.client.post("/v1/auth/role-mappings", headers=aw.headers("a"), json={
        "name": "ci-builder", "roles": ["builder"], "rules": {"field": {"name": "realm", "equals": "ci"}}})
    return resp.json()


def test_pinned_keys_sub_pattern_and_role_from_mappings(aw):
    idp = Idp()
    _create(aw, idp)
    ctx = aw.chain.authenticate("Bearer " + idp.token("aud-ci", subject="svc-deploy"))
    assert ctx.role == Role.builder and ctx.user_id == "svc-deploy" and ctx.tenant_id == aw.tenant_ids["a"]
    assert aw.client.get("/v1/me", headers=bearer(idp.token("aud-ci", subject="svc-x"))).json()["user_id"] == "svc-x"
    with pytest.raises(FailClosedError):
        aw.chain.authenticate("Bearer " + idp.token("aud-ci", subject="human-1"))
    other = Idp(issuer=idp.issuer)
    with pytest.raises(FailClosedError):
        aw.chain.authenticate("Bearer " + other.token("aud-ci", subject="svc-deploy"))


def test_maximum_token_lifetime_is_enforced(aw):
    idp = Idp()
    _create(aw, idp, max_lifetime_seconds=600)
    assert aw.chain.authenticate("Bearer " + idp.token("aud-ci", subject="svc-a", lifetime=600)).role == Role.builder
    with pytest.raises(FailClosedError):
        aw.chain.authenticate("Bearer " + idp.token("aud-ci", subject="svc-a", lifetime=601))


def test_expired_and_audience_mismatch_fail_closed_or_are_unrecognised(aw):
    idp = Idp()
    _create(aw, idp)
    with pytest.raises(FailClosedError):
        aw.chain.authenticate("Bearer " + idp.token("aud-ci", subject="svc-a", iat=1, exp=int(time.time()) - 5))
    assert aw.client.get("/v1/me", headers=bearer(idp.token("another-aud", subject="svc-a"))).status_code == 401


def test_jwks_url_variant_uses_the_fetcher(aw):
    idp = Idp()
    aw.fetcher.documents[idp.issuer + "/keys"] = idp.jwks
    body = {"type": "jwt", "name": "ci", "config": {"issuer": idp.issuer, "audience": "aud-ci", "sub_pattern": "svc-*",
                                                    "jwks_url": idp.issuer + "/keys"}}
    assert aw.client.post("/v1/auth/realms", json=body, headers=aw.headers("a")).status_code == 201
    aw.client.post("/v1/auth/role-mappings", headers=aw.headers("a"), json={
        "name": "ci", "roles": ["viewer"], "rules": {"field": {"name": "realm", "equals": "ci"}}})
    assert aw.chain.authenticate("Bearer " + idp.token("aud-ci", subject="svc-1")).role == Role.viewer
    assert aw.fetcher.calls.count(idp.issuer + "/keys") == 1
    aw.chain.authenticate("Bearer " + idp.token("aud-ci", subject="svc-2"))
    assert aw.fetcher.calls.count(idp.issuer + "/keys") == 1  # cached


def test_jwt_realm_config_validation(aw):
    idp = Idp()
    base = {"issuer": idp.issuer, "audience": "aud-v", "sub_pattern": "svc-*"}
    h = aw.headers("a")

    def post(config, name="v"):
        return aw.client.post("/v1/auth/realms", json={"type": "jwt", "name": name, "config": config}, headers=h)

    assert post({**base}).status_code == 422                                          # neither keys nor jwks_url
    assert post({**base, "keys": [idp.jwk], "jwks_url": idp.issuer + "/k"}).status_code == 422  # both
    assert post({**base, "keys": [{**idp.jwk, "d": "AAAA"}]}).status_code == 422       # private key material
    assert post({"issuer": idp.issuer, "audience": "aud-v", "keys": [idp.jwk]}).status_code == 422  # no sub pattern
    assert post({**base, "keys": [idp.jwk], "max_lifetime_seconds": 0}).status_code == 422
    assert post({**base, "keys": [idp.jwk], "internal": True}).status_code == 422
    assert post({**base, "keys": [idp.jwk], "surprise": 1}).status_code == 422
    assert post({**base, "keys": [idp.jwk]}).status_code == 201
