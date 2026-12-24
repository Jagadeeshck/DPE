"""Role-mapping rule engine (design Property 7: identity provider groups map to the highest-privilege role)."""

from __future__ import annotations
import sys
from pathlib import Path
import pytest
from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "properties"))
from core_support import PROPERTY_SETTINGS  # noqa: E402
from dpe.tenancy import Role  # noqa: E402
from dpe_api.auth_realms.role_mapping import evaluate_rules, legacy_group_rules, resolve_roles  # noqa: E402
from dpe_api.authn import OidcAuthenticator  # noqa: E402

ORDER = ["viewer", "builder", "approver", "admin"]
FACTS = {
    "realm": "corp",
    "username": "alice",
    "email": "alice@example.test",
    "claims": {"groups": ["ops", "dev"], "dept": "eng", "n": 3},
}


def field(name, **op):
    return {"field": {"name": name, **op}}


def mapping(roles, rules, enabled=True):
    return {"enabled": enabled, "roles": roles, "rules": rules}


def test_field_operators():
    assert evaluate_rules(field("realm", equals="corp"), FACTS)
    assert not evaluate_rules(field("realm", equals="Corp"), FACTS)
    assert evaluate_rules(field("username", **{"in": ["bob", "alice"]}), FACTS)
    assert evaluate_rules(field("claims.groups", any_of=["x", "dev"]), FACTS)
    assert evaluate_rules(field("claims.dept", any_of=["eng"]), FACTS)
    assert not evaluate_rules(field("claims.groups", any_of=["x"]), FACTS)
    assert evaluate_rules(field("email", glob="*@example.test"), FACTS)
    assert not evaluate_rules(field("email", glob="*@other.test"), FACTS)
    assert not evaluate_rules(field("claims.missing", equals="x"), FACTS)
    assert not evaluate_rules(field("claims.n", equals="3"), FACTS)


def test_composition_all_any_except():
    corp, ops, admin = (
        field("realm", equals="corp"),
        field("claims.groups", any_of=["ops"]),
        field("username", equals="root"),
    )
    assert evaluate_rules({"all": [corp, ops]}, FACTS)
    assert evaluate_rules({"any": [admin, ops]}, FACTS)
    assert not evaluate_rules({"all": [corp, {"except": ops}]}, FACTS)
    assert evaluate_rules({"all": [corp, {"except": admin}]}, FACTS)


@pytest.mark.parametrize(
    "rules",
    [
        None,
        [],
        "x",
        {},
        {"all": []},
        {"any": []},
        {"all": "x"},
        {"unknown": 1},
        {"all": [], "any": []},
        {"except": field("realm", equals="corp")},  # except outside all
        {"any": [{"except": field("realm", equals="other")}]},  # except inside any
        {"all": [{"except": field("realm", equals="other")}]},  # only negations
        field("bogus", equals="x"),
        field("claims.", equals="x"),
        field("realm"),
        field("realm", equals=1),
        field("realm", equals="a", glob="b"),
        field("realm", **{"in": "corp"}),
        field("realm", any_of=[1]),
        {"field": "realm"},
        {"field": {"equals": "corp"}},
        field("realm", glob="*" * 5),
        field("realm", frob="x"),
    ],
)
def test_malformed_rules_never_match(rules):
    assert evaluate_rules(rules, FACTS) is False


def test_too_deep_nesting_fails_closed():
    rule = field("realm", equals="corp")
    for _ in range(12):
        rule = {"all": [rule]}
    assert evaluate_rules(rule, FACTS) is False


def test_resolve_roles_highest_wins_and_disabled_is_ignored():
    always = field("realm", equals="corp")
    mappings = [
        mapping(["viewer"], always),
        mapping(["approver"], always),
        mapping(["admin"], always, enabled=False),
        mapping(["admin"], field("realm", equals="other")),
    ]
    assert resolve_roles(mappings, FACTS) is Role.approver
    assert resolve_roles([], FACTS) is None and resolve_roles(None, FACTS) is None
    assert resolve_roles([mapping(["superuser"], always)], FACTS) is None
    assert resolve_roles([mapping("admin", always)], FACTS) is None


def test_resolve_roles_accepts_stored_records():
    from dpe_store import InMemoryRepository
    from dpe.tenancy import TenantContext

    repo = InMemoryRepository()
    tenant = repo.platform.tenants.create("t")
    ctx = TenantContext(tenant_id=tenant.id, user_id="u", role=Role.admin)
    stored = repo.for_tenant(ctx).role_mappings.create("m", ["builder"], field("realm", equals="corp"))
    assert resolve_roles([stored], FACTS) is Role.builder


# Feature: dpe-multitenant-platform, Property 7: Identity provider group mapping
junk = st.one_of(
    st.none(),
    st.integers(),
    st.booleans(),
    st.text(max_size=4),
    st.lists(st.integers(), max_size=2),
    st.dictionaries(st.text(max_size=3), st.integers(), max_size=2),
)
leaf = st.one_of(
    st.builds(lambda n, v: field(n, equals=v), st.sampled_from(["realm", "username", "claims.groups", "bogus"]), junk),
    st.builds(lambda v: field("claims.groups", any_of=v), junk),
    st.builds(lambda v: {"field": v}, junk),
    junk,
)
rules_strategy = st.recursive(
    leaf,
    lambda children: st.one_of(
        st.builds(lambda c: {"all": c}, st.lists(children, max_size=3)),
        st.builds(lambda c: {"any": c}, st.lists(children, max_size=3)),
        st.builds(lambda c: {"except": c}, children),
    ),
    max_leaves=8,
)
facts_strategy = st.one_of(
    junk, st.fixed_dictionaries({"realm": junk, "username": junk, "email": junk, "claims": junk})
)


@PROPERTY_SETTINGS
@given(rules=rules_strategy, facts=facts_strategy)
def test_malformed_rules_and_facts_never_raise(rules, facts):
    assert isinstance(evaluate_rules(rules, facts), bool)


@PROPERTY_SETTINGS
@given(entries=st.lists(st.tuples(st.sampled_from(ORDER + ["bogus"]), st.booleans(), st.booleans()), max_size=8))
def test_highest_enabled_matching_role_wins_and_no_match_is_none(entries):
    match, no_match = field("realm", equals="corp"), field("realm", equals="nope")
    mappings = [mapping([role], match if matches else no_match, enabled) for role, enabled, matches in entries]
    granted = [role for role, enabled, matches in entries if enabled and matches and role in ORDER]
    expected = max(granted, key=ORDER.index) if granted else None
    result = resolve_roles(mappings, FACTS)
    assert (result.value if result else None) == expected


# Feature: dpe-multitenant-platform, Property 7: Identity provider group mapping
names = st.sampled_from(["g-viewers", "g-builders", "g-approvers", "g-admins", "g-ops", "G-Admins", "g-x"])
role_values = st.one_of(
    st.sampled_from(ORDER),
    st.sampled_from(ORDER),
    st.sampled_from(["superuser", "Admin", "", "root"]),
    st.none(),
    st.integers(),
    st.lists(st.text(max_size=2), max_size=2),
)


@PROPERTY_SETTINGS
@given(
    group_roles=st.dictionaries(names, role_values, max_size=8),
    groups=st.lists(st.one_of(names, st.none(), st.integers(), st.booleans()), max_size=8),
    claim=st.sampled_from([None, "groups", "roles", "unit-test-groups", "a.b"]),
    as_string=st.booleans(),
)
def test_legacy_group_mapping_equals_the_old_authenticator(group_roles, groups, claim, as_string):
    settings = {"idp_group_roles": group_roles}
    if claim is not None:
        settings["idp_groups_claim"] = claim
    value = groups[0] if (as_string and groups and isinstance(groups[0], str)) else groups
    claims = {claim or "groups": value}
    old = OidcAuthenticator._role_from_groups(settings, claims)
    new = resolve_roles(legacy_group_rules(settings), {"claims": claims})
    assert new == old


def test_legacy_group_rules_shape():
    rules = legacy_group_rules(
        {"idp_groups_claim": "roles", "idp_group_roles": {"a": "admin", "b": "viewer", "c": "x"}}
    )
    assert [(r["roles"], r["rules"]["field"]["any_of"]) for r in rules] == [(["viewer"], ["b"]), (["admin"], ["a"])]
    assert rules[0]["rules"]["field"]["name"] == "claims.roles"
    assert legacy_group_rules({}) == [] and legacy_group_rules({"idp_group_roles": "junk"}) == []
