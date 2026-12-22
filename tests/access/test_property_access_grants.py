"""Property 43: grants are approved and bounded."""
from __future__ import annotations

import re
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from access_fakes import ServiceEnv
from access_strategies import MODES, scopes
from dpe_api.access.service import AccessError

READ = {"USAGE", "SELECT"}
WRITE = {"INSERT", "UPDATE", "DELETE"}
_OBJECT = re.compile(r'^(?P<type>[A-Z ]+?) (?P<path>".*")$')


def _parse(text: str) -> tuple[str, tuple[str, ...]]:
    match = _OBJECT.match(text)
    assert match, text
    return match.group("type"), tuple(match.group("path")[1:-1].split('"."'))


def _inside(object_text: str, scope: dict[str, Any]) -> bool:
    """Independent oracle: is the object inside the approved scope? (not the code under test)"""
    kind, path = _parse(object_text)
    databases = set(scope["databases"])
    schemas = {tuple(s) for s in scope["schemas"]}
    tables = {tuple(t) for t in scope["tables"]}
    if kind == "WAREHOUSE":
        return path[0] in scope["warehouses"]
    if kind in ("ALL TABLES IN DATABASE", "ALL SCHEMAS IN DATABASE"):
        return path[0] in databases
    if kind == "DATABASE":
        return path[0] in databases or any(s[0] == path[0] for s in schemas) or any(t[0] == path[0] for t in tables)
    if kind == "SCHEMA":
        return path[0] in databases or path in schemas or any(t[:2] == path for t in tables)
    if kind == "ALL TABLES IN SCHEMA":
        return path[0] in databases or path in schemas
    if kind == "TABLE":
        return path[0] in databases or path[:2] in schemas or path in tables
    return False


def _expected_outcome(has_owner: bool, decisions: list[tuple[str, str]]) -> str:
    """Replay the decisions: the first decision of a kind counts, a rejection ends the request, and decisions on a
    decided request are refused."""
    required = {"tenant_approver", "data_owner"} if has_owner else {"tenant_approver"}
    seen: dict[str, str] = {}
    for kind, decision in decisions:
        if (kind == "data_owner" and not has_owner) or kind in seen:
            continue
        seen[kind] = decision
        if decision == "rejected":
            return "rejected"
        if required <= {k for k, d in seen.items() if d == "approved"}:
            return "approved"
    return "pending"


DECISIONS = st.lists(st.tuples(st.sampled_from(["tenant_approver", "data_owner"]),
                               st.sampled_from(["approved", "rejected"])), max_size=5)


# Feature: dpe-multitenant-platform, Property 43: Access grants are approved and bounded
@settings(max_examples=100, deadline=None)
@given(scope=scopes(), mode=MODES, has_owner=st.booleans(), decisions=DECISIONS)
def test_grant_exists_iff_every_required_approval_and_stays_within_mode_and_scope(
        scope: dict[str, Any], mode: str, has_owner: bool, decisions: list[tuple[str, str]]) -> None:
    env = ServiceEnv(data_owner="owner" if has_owner else None)
    before = env.platform.snapshot()
    request = env.submit(mode=mode, scope=scope)
    for kind, decision in decisions:
        who = "approver" if kind == "tenant_approver" else "owner"
        try:
            env.decide(request.id, decision, who=who)
        except AccessError as exc:
            assert exc.status in (403, 409)
    expected = _expected_outcome(has_owner, decisions)
    state = env.request(request.id).state
    assert state == {"approved": "approved", "rejected": "rejected", "pending": "pending_approval"}[expected]
    final = env.grant(request.id)
    grants = env.tenant_repo.access_grants.list()
    if expected == "approved":
        assert final.state == "active" and len(grants) == 1
        privileges = env.platform.privileges_of(grants[0].role_name)
        assert privileges
        allowed = READ | (WRITE if mode == "write" else set())
        for privilege, object_text in privileges:
            assert privilege in allowed, (privilege, object_text)
            assert _inside(object_text, scope), (privilege, object_text, scope)
        if mode == "read":
            assert not {p for p, _ in privileges} & WRITE
    else:
        assert grants == [] and env.platform.executed == [] and env.platform.snapshot() == before
        assert final.state == state


# Feature: dpe-multitenant-platform, Property 43: Access grants are approved and bounded
@settings(max_examples=100, deadline=None)
@given(scope=scopes(), has_owner=st.booleans(),
       flavor=st.sampled_from(["write_in_read", "outside_scope", "ownership_statement", "wrong_mode"]))
def test_a_connector_plan_wider_than_the_approval_fails_closed_before_apply(
        scope: dict[str, Any], has_owner: bool, flavor: str) -> None:
    env = ServiceEnv(flavor=flavor, data_owner="owner" if has_owner else None)
    request = env.submit(mode="read", scope=scope)
    env.decide(request.id, "approved")
    if has_owner:
        env.decide(request.id, "approved", who="owner")
    final = env.grant(request.id)
    assert final.state == "failed" and final.reason == "plan_out_of_bounds"
    assert env.hostile[-1].apply_calls == 0
    assert env.platform.executed == [] and env.tenant_repo.access_grants.list() == []
