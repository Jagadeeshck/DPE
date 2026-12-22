"""Authorization: identity provider groups map to the highest-privilege role, no mapped group means no access (3.8)."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core_support import IDP_AUDIENCE, IDP_ISSUER_PREFIX, PROPERTY_SETTINGS, FakeIdpVerifier, idp_claims, make_jwt
from dpe.tenancy import Role
from dpe_api.authn import ROLE_RANK, AuthenticationError, OidcAuthenticator
from dpe_store import InMemoryRepository

ISSUER = f"{IDP_ISSUER_PREFIX}property-07"

# The privilege order, written out independently of ROLE_RANK.
ORDER = ["viewer", "builder", "approver", "admin"]

group_names = st.sampled_from(
    ["g-viewers", "g-builders", "g-approvers", "g-admins", "g-ops", "g-other", "g-x", "G-Admins"])
valid_role_values = st.sampled_from(ORDER)
bad_role_values = st.one_of(
    st.sampled_from(["superuser", "Admin", "ADMIN", " admin", "admin ", "", "root", "owner"]),
    st.none(), st.integers(), st.lists(st.text(max_size=3), max_size=2),
    st.dictionaries(st.text(max_size=2), st.none()),
)
mappings = st.dictionaries(group_names, st.one_of(valid_role_values, valid_role_values, bad_role_values), max_size=8)
junk_groups = st.one_of(st.none(), st.integers(), st.lists(st.text(max_size=3), max_size=2), st.booleans())
group_lists = st.lists(st.one_of(group_names, group_names, junk_groups), max_size=8)
claim_names = st.sampled_from([None, "groups", "roles", "unit-test-groups"])


def expected_role(mapping, groups):
    """Highest-privilege role among mapped groups with a valid role string, or None."""
    roles = []
    for group in groups:
        if isinstance(group, str) and group in (mapping or {}):
            value = mapping[group]
            if isinstance(value, str) and value in ORDER:
                roles.append(value)
    return max(roles, key=ORDER.index) if roles else None


def _claims_for(claim_name, groups, as_string_claim):
    claim = claim_name or "groups"
    value = groups[0] if (as_string_claim and groups and isinstance(groups[0], str)) else groups
    return claim, value


def test_rank_table_matches_the_documented_order():
    assert [r.value for r in sorted(ROLE_RANK, key=ROLE_RANK.__getitem__)] == ORDER


# Feature: dpe-multitenant-platform, Property 7: Identity provider group mapping
@PROPERTY_SETTINGS
@given(mapping=mappings, groups=group_lists, claim_name=claim_names, as_string=st.booleans())
def test_role_from_groups_is_the_highest_mapped_role(mapping, groups, claim_name, as_string):
    settings = {"idp_group_roles": mapping}
    if claim_name is not None:
        settings["idp_groups_claim"] = claim_name
    claim, value = _claims_for(claim_name, groups, as_string)
    claims = {claim: value}
    # Groups under any other claim name carry no weight.
    decoy = "decoy-claim" if claim != "decoy-claim" else "other-claim"
    claims[decoy] = list(mapping)

    role = OidcAuthenticator._role_from_groups(settings, claims)

    considered = [value] if isinstance(value, str) else value
    expected = expected_role(mapping, considered)
    assert (role.value if role is not None else None) == expected
    if role is not None:
        assert isinstance(role, Role)


# Feature: dpe-multitenant-platform, Property 7: Identity provider group mapping
@PROPERTY_SETTINGS
@given(mapping=mappings, groups=group_lists, claim_name=claim_names, as_string=st.booleans(),
       subject=st.from_regex(r"[a-z0-9]{1,12}", fullmatch=True))
def test_oidc_authenticator_grants_the_highest_mapped_role_or_nothing(mapping, groups, claim_name, as_string, subject):
    repo = InMemoryRepository()
    settings = {"oidc_issuer": ISSUER, "oidc_audience": IDP_AUDIENCE, "idp_group_roles": mapping}
    if claim_name is not None:
        settings["idp_groups_claim"] = claim_name
    tenant = repo.platform.tenants.create("unit-test-idp-tenant", settings)
    authenticator = OidcAuthenticator(repo, FakeIdpVerifier())
    claim, value = _claims_for(claim_name, groups, as_string)
    token = make_jwt({**idp_claims(ISSUER, subject, []), claim: value})
    expected = expected_role(mapping, [value] if isinstance(value, str) else value)

    if expected is None:
        with pytest.raises(AuthenticationError):
            authenticator.authenticate(f"Bearer {token}")
        return
    ctx = authenticator.authenticate(f"Bearer {token}")
    assert ctx.role.value == expected
    assert (ctx.tenant_id, ctx.user_id) == (tenant.id, subject)


# Feature: dpe-multitenant-platform, Property 7: Identity provider group mapping
@PROPERTY_SETTINGS
@given(mapped=st.lists(st.sampled_from(ORDER), min_size=1, max_size=4, unique=True),
       extra=st.lists(group_names, max_size=3))
def test_more_groups_never_lower_the_role(mapped, extra):
    """One group per role. Adding groups to the claim can only keep or raise the resulting role."""
    mapping = {f"map-{role}": role for role in mapped}
    base = [f"map-{role}" for role in mapped]
    settings = {"idp_group_roles": mapping}
    role = OidcAuthenticator._role_from_groups(settings, {"groups": base})
    assert role.value == max(mapped, key=ORDER.index)
    for group in extra:
        wider = OidcAuthenticator._role_from_groups(settings, {"groups": base + [group]})
        assert ROLE_RANK[wider] >= ROLE_RANK[role]
    assert OidcAuthenticator._role_from_groups(settings, {"groups": [g for g in extra if g not in mapping]}) is None
