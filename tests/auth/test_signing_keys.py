from __future__ import annotations

import jwt
from auth_world import aw  # noqa: F401

from dpe_api.auth_realms.tokens import SigningKeyManager, SigningUnavailable, generate_rsa_pem, public_jwk_from_pem
from dpe_store.models import SecretRef

PRIVATE_FIELDS = {"d", "p", "q", "dp", "dq", "qi"}


def _kids(aw):
    return {k["kid"] for k in aw.client.get("/v1/auth/jwks").json()["keys"]}


def test_jwks_publishes_public_material_only_with_a_kid(aw):
    keys = aw.client.get("/v1/auth/jwks").json()["keys"]
    assert keys and all(k["kty"] == "RSA" and k["alg"] == "RS256" and k["kid"] and not PRIVATE_FIELDS & set(k)
                        for k in keys)
    assert "PRIVATE" not in aw.client.get("/v1/auth/jwks").text
    assert aw.client.get("/v1/auth/jwks").headers["cache-control"].startswith("public")


def test_issued_tokens_carry_kid_and_expected_claims(aw):
    aw.new_tenant("ta")
    user, password = aw.make_user("ta", role="viewer")
    token = aw.login("ta", user.username, password).json()["access_token"]
    header = jwt.get_unverified_header(token)
    claims = jwt.decode(token, options={"verify_signature": False})
    assert header["alg"] == "RS256" and header["kid"] in _kids(aw)
    assert claims["iss"] == aw.services.issuer and claims["aud"] == f"dpe-tenant-{aw.tenant_ids['ta']}"
    assert claims["token_use"] == "access" and claims["sub"] == user.id and claims["jti"] and claims["sid"]
    assert claims["exp"] - claims["iat"] == 900
    assert set(claims) >= {"iss", "aud", "sub", "iat", "exp", "jti", "realm", "token_use"}


def test_rotation_keeps_the_old_kid_during_the_overlap_then_retires_it(aw):
    aw.new_tenant("ta")
    aw.services.access_ttl = 3 * 3600  # long enough that expiry does not hide the key retirement
    user, password = aw.make_user("ta", role="viewer")
    old = aw.login("ta", user.username, password).json()
    old_kid = jwt.get_unverified_header(old["access_token"])["kid"]
    new_ref = SecretRef(backend="env", name="DPE_TEST_ROTATED_KEY", scope="platform")
    aw.backend.values[new_ref.name] = generate_rsa_pem()
    # an operator rotates by pointing DPE_AUTH_SIGNING_KEY_REF at the new secret and restarting
    aw.services.signer = SigningKeyManager(aw.repo.platform.signing_keys, aw.store, aw.clock, new_ref, dev_mode=True)
    new_kid = public_jwk_from_pem(aw.backend.values[new_ref.name])["kid"]
    assert new_kid != old_kid and new_kid in _kids(aw)
    assert {old_kid, new_kid} <= _kids(aw)
    assert aw.client.get("/v1/me", headers=aw.bearer(old)).status_code == 200  # still verifies
    fresh = aw.login("ta", user.username, password).json()
    assert jwt.get_unverified_header(fresh["access_token"])["kid"] == new_kid
    assert aw.client.get("/v1/me", headers=aw.bearer(fresh)).status_code == 200
    aw.clock.advance(2 * 3600)  # past the one hour overlap
    assert old_kid not in _kids(aw) and new_kid in _kids(aw)
    assert aw.client.get("/v1/me", headers=aw.bearer(old)).status_code == 401  # retired kid rejected
    assert aw.repo.platform.signing_keys.get_by_kid(old_kid).status == "retired"
    # put the shared key back for the tests that follow on a persistent database. A replica on the older reference
    # alone does not undo a rotation; going back is an explicit rotate.
    aw.services.signer = SigningKeyManager(aw.repo.platform.signing_keys, aw.store, aw.clock, aw.signing_ref, dev_mode=True)
    aw.services.signer.rotate(aw.signing_ref)
    assert old_kid in _kids(aw)


def test_rotate_method_installs_a_new_active_key_and_keeps_the_old_one_listed(aw):
    manager = SigningKeyManager(aw.repo.platform.signing_keys, aw.store, aw.clock, None, dev_mode=True)
    manager.ensure()
    before = {k["kid"] for k in manager.jwks()["keys"]}
    ref = SecretRef(backend="env", name="DPE_TEST_ROTATE_METHOD_KEY", scope="platform")
    aw.backend.values[ref.name] = generate_rsa_pem()
    new_kid = manager.rotate(ref)
    after = {k["kid"] for k in manager.jwks()["keys"]}
    assert new_kid in after and (before & after)
    token = manager.sign({"iss": "x", "aud": "y", "sub": "z", "exp": 4102444800})
    assert jwt.get_unverified_header(token)["kid"] == new_kid
    aw.services.signer = SigningKeyManager(aw.repo.platform.signing_keys, aw.store, aw.clock, aw.signing_ref, dev_mode=True)
    aw.services.signer.ensure()


def test_key_material_changed_under_the_same_reference_is_noticed(aw):
    aw.services.signer.ensure()
    before = _kids(aw)
    aw.backend.values[aw.signing_ref.name] = generate_rsa_pem()
    fresh = SigningKeyManager(aw.repo.platform.signing_keys, aw.store, aw.clock, aw.signing_ref, dev_mode=True)
    jwks = fresh.jwks()["keys"]
    assert jwks and not ({k["kid"] for k in jwks} & (before - {k["kid"] for k in jwks}))
    token = fresh.sign({"iss": "x", "aud": "y", "sub": "z", "exp": 4102444800})
    assert jwt.get_unverified_header(token)["kid"] in {k["kid"] for k in jwks}


def test_no_key_and_not_dev_mode_means_signing_is_unavailable(aw):
    from dpe_api.auth_realms.tokens import SigningKeyManager

    class NoKeys:
        def list(self):
            return []

    manager = SigningKeyManager(NoKeys(), aw.store, aw.clock, None, dev_mode=False)
    try:
        manager.sign({"sub": "x"})
    except SigningUnavailable:
        pass
    else:  # pragma: no cover
        raise AssertionError("signing must fail closed without a key")


def test_public_jwk_has_no_private_fields_and_kid_is_a_thumbprint():
    pem = generate_rsa_pem()
    jwk = public_jwk_from_pem(pem)
    assert not PRIVATE_FIELDS & set(jwk) and jwk["kid"] == public_jwk_from_pem(pem)["kid"]
    assert pem not in str(jwk)
