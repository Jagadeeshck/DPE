"""Authentication: missing, malformed, expired, tampered or unknown credentials are rejected (task 3.7)."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core_support import (
    IDP_AUDIENCE,
    IDP_ISSUER_PREFIX,
    IDP_NOW,
    PROPERTY_SETTINGS,
    build_app,
    idp_claims,
    make_jwt,
    fill_path,
    send,
    v1_routes,
)
from dpe.tenancy import Role
from dpe_api.authn import AuthenticationError
from dpe_api.guards import UNAUTHORIZED_BODY
from dpe_store import InMemoryRepository

ISSUER = f"{IDP_ISSUER_PREFIX}property-06"
UNAUTHORIZED = {"detail": UNAUTHORIZED_BODY}

# Header values the HTTP stack can carry: printable ASCII.
ascii_text = st.text(st.characters(min_codepoint=32, max_codepoint=126), max_size=60)
any_text = st.text(max_size=60)
random_tokens = st.from_regex(r"[A-Za-z0-9_\-]{1,40}", fullmatch=True)
subjects = st.from_regex(r"[a-z0-9]{1,12}", fullmatch=True)


@pytest.fixture(scope="module")
def world():
    harness = build_app(InMemoryRepository())
    tenant_id = harness.add_tenant()
    oidc_tenant = harness.repo.platform.tenants.create("unit-test-oidc-tenant", {
        "oidc_issuer": ISSUER, "oidc_audience": IDP_AUDIENCE,
        "idp_group_roles": {"unit-test-admins": "admin", "unit-test-viewers": "viewer"}})
    routes = [(m, p) for m, p, _, _ in v1_routes(harness.app)]
    return harness, tenant_id, oidc_tenant.id, routes


def _flip(text: str, index: int) -> str:
    """Change one character of ``text`` to a different base64url character."""
    i = index % len(text)
    return text[:i] + ("A" if text[i] != "A" else "B") + text[i + 1:]


@st.composite
def invalid_credentials(draw, harness, tenant_id: str):
    """(kind, Authorization header value or None) for one invalid credential."""
    valid_token = harness.token(tenant_id, draw(st.sampled_from(list(Role))))
    subject = draw(subjects)
    good = make_jwt(idp_claims(ISSUER, subject, ["unit-test-admins"]))
    head, body, sig = good.split(".")
    kind = draw(st.sampled_from([
        "missing", "empty", "scheme_only", "whitespace", "wrong_scheme", "wrong_scheme_valid_token",
        "no_scheme", "random_text", "random_token", "expired_jwt", "tampered_signature", "tampered_payload",
        "wrong_audience", "unknown_issuer", "truncated_jwt", "unmapped_groups", "unknown_tenant_jwt",
    ]))
    if kind == "missing":
        return kind, None
    if kind == "empty":
        return kind, ""
    if kind == "scheme_only":
        return kind, draw(st.sampled_from(["Bearer", "Bearer ", "bearer", "BEARER  "]))
    if kind == "whitespace":
        return kind, draw(st.text(" \t", min_size=1, max_size=8))
    if kind == "wrong_scheme":
        scheme = draw(st.sampled_from(["Basic", "Token", "Digest", "Negotiate", "Bearer:", "Bear"]))
        return kind, f"{scheme} {draw(random_tokens)}"
    if kind == "wrong_scheme_valid_token":
        return kind, f"Basic {valid_token}"
    if kind == "no_scheme":
        return kind, valid_token
    if kind == "random_text":
        return kind, draw(ascii_text)
    if kind == "random_token":
        return kind, f"Bearer {draw(random_tokens)}"
    if kind == "expired_jwt":
        exp = draw(st.integers(min_value=0, max_value=IDP_NOW))
        return kind, "Bearer " + make_jwt(idp_claims(ISSUER, subject, ["unit-test-admins"], exp=exp))
    if kind == "tampered_signature":
        return kind, f"Bearer {head}.{body}.{_flip(sig, draw(st.integers(0, 10 ** 6)))}"
    if kind == "tampered_payload":
        # A viewer token whose payload is swapped for an admin payload, keeping the viewer signature.
        viewer = make_jwt(idp_claims(ISSUER, subject, ["unit-test-viewers"])).split(".")
        return kind, f"Bearer {viewer[0]}.{body}.{viewer[2]}"
    if kind == "wrong_audience":
        claims = idp_claims(ISSUER, subject, ["unit-test-admins"])
        claims["aud"] = "unit-test-other-audience"
        return kind, "Bearer " + make_jwt(claims)
    if kind == "unknown_issuer":
        return kind, "Bearer " + make_jwt(idp_claims(f"{IDP_ISSUER_PREFIX}unknown-{subject}", subject, ["x"]))
    if kind == "truncated_jwt":
        return kind, "Bearer " + good[:draw(st.integers(1, len(good) - 1))]
    if kind == "unmapped_groups":
        groups = draw(st.lists(st.text("abcdef-", min_size=1, max_size=8), max_size=4))
        return kind, "Bearer " + make_jwt(idp_claims(ISSUER, subject, groups))
    return kind, "Bearer " + make_jwt(idp_claims(ISSUER, "", ["unit-test-admins"]))  # empty subject


# Feature: dpe-multitenant-platform, Property 6: Invalid credentials are rejected
@PROPERTY_SETTINGS
@given(data=st.data())
def test_invalid_credentials_raise_authentication_error(world, data):
    harness, tenant_id, _, _ = world
    kind, header = data.draw(invalid_credentials(harness, tenant_id))
    with pytest.raises(AuthenticationError) as raised:
        harness.auth.authenticate(header)
    assert str(raised.value) == "" and raised.value.args == ()
    # The chain gives one failure, whichever authenticator rejected it.
    for authenticator in (harness.tokens, harness.oidc):
        with pytest.raises(AuthenticationError):
            authenticator.authenticate(header)


# Feature: dpe-multitenant-platform, Property 6: Invalid credentials are rejected
@PROPERTY_SETTINGS
@given(data=st.data())
def test_invalid_credentials_get_one_fixed_401_on_every_route(world, data):
    harness, tenant_id, _, routes = world
    _, header = data.draw(invalid_credentials(harness, tenant_id))
    method, path = data.draw(st.sampled_from(routes))
    headers = {} if header is None else {"Authorization": header}
    resp = send(harness.client, method, fill_path(path, {}, "unit-test-id"), headers)
    assert resp.status_code == 401
    assert resp.json() == UNAUTHORIZED
    assert resp.headers["www-authenticate"] == "Bearer"
    for secret in (tenant_id, "unit-test-oidc-tenant"):
        assert secret not in resp.text


# Feature: dpe-multitenant-platform, Property 6: Invalid credentials are rejected
@PROPERTY_SETTINGS
@given(text=any_text)
def test_arbitrary_text_is_never_accepted_as_a_credential(world, text):
    harness, _, _, _ = world
    with pytest.raises(AuthenticationError):
        harness.auth.authenticate(text)
    with pytest.raises(AuthenticationError):
        harness.auth.authenticate(f"Bearer {text}")


def test_a_valid_credential_still_works(world):
    """Guard against a vacuous property: the same app accepts a good token and a good JWT."""
    harness, tenant_id, oidc_tenant_id, _ = world
    assert harness.client.get("/v1/me", headers=harness.headers(tenant_id, Role.viewer)).status_code == 200
    token = make_jwt(idp_claims(ISSUER, "unit-test-subject", ["unit-test-admins"]))
    resp = harness.client.get("/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200 and resp.json()["tenant_id"] == oidc_tenant_id
