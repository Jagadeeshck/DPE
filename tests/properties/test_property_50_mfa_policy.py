"""Property 50: sign-in requires MFA iff the user is a platform operator, is enrolled, or has a role in the policy."""
from __future__ import annotations
from types import SimpleNamespace
from hypothesis import given, settings, strategies as st
from dpe.tenancy import Role
from dpe_api.auth_realms.sessions import mfa_required_for
ROLES = st.sampled_from(list(Role))
POLICIES = st.lists(st.sampled_from([r.value for r in Role]), max_size=len(Role)).map(
    lambda roles: {"mfa_policy": {"required_roles": roles}})


# Feature: dpe-multitenant-platform, Property 50: MFA policy
@settings(max_examples=200, deadline=None)
@given(tenant_settings=st.one_of(st.just({}), st.just({"mfa_policy": {}}), st.just({"mfa_policy": "bad"}), POLICIES),
       role=ROLES, platform=st.booleans(), enrolled=st.booleans())
def test_mfa_is_required_iff_operator_or_enrolled_or_role_in_policy(tenant_settings, role, platform, enrolled):
    tenant = SimpleNamespace(settings=tenant_settings)
    policy = tenant_settings.get("mfa_policy")
    listed = isinstance(policy, dict) and role.value in policy.get("required_roles", [])
    assert mfa_required_for(tenant, role, platform, enrolled) == (platform or enrolled or listed)
