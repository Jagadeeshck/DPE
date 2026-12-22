"""Property 1: a tenant cannot see or change another tenant's resources, on both repository backends."""
from __future__ import annotations

import uuid
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dpe_store.models import (
    ApprovalDecision,
    ApprovalType,
    ConnectionStatus,
    EnvironmentType,
    IncidentState,
    RunAction,
    RunStatus,
    SecretRef,
)

from core_support import BACKENDS, PROPERTY_SETTINGS, json_objects, names, new_ctx, open_repo

KINDS = ["workspace", "project", "environment", "blueprint", "run", "approval", "connection", "account",
         "incident", "usage", "quota", "agent_task"]

# Feature: dpe-multitenant-platform, Property 1: Cross-tenant isolation of reads


def _build(t, ctx, kinds: list[str], labels: list[str], components: list[Any]) -> list[tuple[str, str]]:
    """Create one resource per drawn kind (and the parents it needs) as tenant A. Returns (kind, id) pairs."""
    made: list[tuple[str, str]] = []
    last: dict[str, Any] = {}
    counter = iter(range(10_000))

    def need(kind: str):
        if kind not in last:
            create(kind)
        return last[kind]

    def create(kind: str) -> None:
        n = next(counter)
        label = labels[n % len(labels)]
        if kind == "workspace":
            rec = t.workspaces.create(label, "d")
        elif kind == "project":
            rec = t.projects.create(label)
        elif kind == "environment":
            rec = t.environments.create(need("project").id, f"env-{n}", EnvironmentType.staging)
        elif kind == "blueprint":
            env = need("environment")
            rec = t.blueprints.create_version(env.project_id, env.id, components[n % len(components)])
        elif kind == "run":
            rec = t.runs.create(need("blueprint").id, RunAction.plan)
        elif kind == "approval":
            rec = t.approvals.create(need("run").id, ApprovalType.apply)
        elif kind == "connection":
            rec = t.connections.create("aws", label, SecretRef(backend="aws-secretsmanager", name=f"ref-{n}",
                                                               scope=ctx.tenant_id))
        elif kind == "account":
            rec = t.accounts.create("aws", f"unit-test-ext-{n}", need("connection").id)
        elif kind == "incident":
            rec = t.incidents.create("high", label)
        elif kind == "usage":
            rec = t.usage.record("deploy_minutes", 1.5)
        elif kind == "quota":
            rec = t.quotas.set(("projects", "environments", "concurrent_runs")[n % 3], n)
        else:
            rec = t.agent_tasks.create("architecture", {"note": label})
        assert rec is not None
        last[kind] = rec
        made.append((kind, rec.id))

    for kind in kinds:
        create(kind)
    return made


def _snapshot(t) -> dict[str, Any]:
    repos = {"workspaces": t.workspaces, "projects": t.projects, "environments": t.environments, "runs": t.runs,
             "approvals": t.approvals, "connections": t.connections, "accounts": t.accounts,
             "incidents": t.incidents, "agent_tasks": t.agent_tasks, "usage": t.usage, "quotas": t.quotas}
    snap: dict[str, Any] = {name: repo.list() for name, repo in repos.items()}
    snap["blueprints"] = [bp for env in t.environments.list() for bp in t.blueprints.versions(env.id)]
    snap["audit"] = t.audit.list()
    return snap


def _get(tb, kind: str, record_id: str):
    return {
        "workspace": tb.workspaces.get, "project": tb.projects.get, "environment": tb.environments.get,
        "blueprint": tb.blueprints.get, "run": tb.runs.get, "approval": tb.approvals.get,
        "connection": tb.connections.get, "account": tb.accounts.get, "incident": tb.incidents.get,
        "agent_task": tb.agent_tasks.get,
    }[kind](record_id)


def _list_ids(tb) -> set[str]:
    ids: set[str] = set()
    for rows in (tb.workspaces.list(), tb.projects.list(), tb.environments.list(), tb.runs.list(),
                 tb.approvals.list(), tb.connections.list(), tb.accounts.list(), tb.incidents.list(),
                 tb.agent_tasks.list(), tb.usage.list(), tb.quotas.list()):
        ids.update(r.id for r in rows)
    return ids


def _denied_changes(tb, kind: str, record_id: str, a_refs: dict[str, Any]) -> list[Any]:
    """Every write B can attempt against A's resource. Each result must be None or False."""
    # a_refs holds the first id of each kind A created, and A's blueprint record under "blueprint_rec".
    if kind == "workspace":
        return [tb.workspaces.update(record_id, name="stolen"), tb.workspaces.delete(record_id)]
    if kind == "project":
        return [tb.projects.update(record_id, name="stolen"), tb.projects.delete(record_id)]
    if kind == "environment":
        return [tb.environments.update(record_id, name="stolen"), tb.environments.delete(record_id),
                tb.environments.bind_account(record_id, a_refs.get("account", str(uuid.uuid4())))]
    if kind == "blueprint":
        bp = a_refs["blueprint_rec"]
        assert tb.blueprints.versions(bp.environment_id) == []
        return [tb.blueprints.create_version(bp.project_id, bp.environment_id, [{"type": "stolen"}]),
                tb.blueprints.get_version(bp.environment_id, bp.version), tb.blueprints.latest(bp.environment_id),
                tb.runs.create(record_id, RunAction.plan)]
    if kind == "run":
        return [tb.runs.transition(record_id, RunStatus.running), tb.runs.update(record_id, error="stolen"),
                tb.approvals.create(record_id, ApprovalType.apply)]
    if kind == "approval":
        return [tb.approvals.decide(record_id, ApprovalDecision.approved, "stolen")]
    if kind == "connection":
        return [tb.connections.set_status(record_id, ConnectionStatus.active),
                tb.accounts.create("aws", "unit-test-ext-b", record_id)]
    if kind == "account":
        return [tb.accounts.set_status(record_id, ConnectionStatus.active)]
    if kind == "incident":
        return [tb.incidents.set_state(record_id, IncidentState.resolved)]
    if kind == "agent_task":
        return [tb.agent_tasks.update(record_id, status="failed", error="stolen")]
    return []


@pytest.mark.parametrize("backend", BACKENDS)
@PROPERTY_SETTINGS
@given(kinds=st.lists(st.sampled_from(KINDS), min_size=1, max_size=14), labels=st.lists(names, min_size=1, max_size=4),
       components=st.lists(st.lists(json_objects, max_size=2), min_size=1, max_size=3))
def test_cross_tenant_reads_and_writes_look_like_missing_records(backend, kinds, labels, components):
    with open_repo(backend) as repo:
        ctx_a, ctx_b = new_ctx(repo), new_ctx(repo)
        ta, tb = repo.for_tenant(ctx_a), repo.for_tenant(ctx_b)
        made = _build(ta, ctx_a, kinds, labels, components)
        a_ids = {record_id for _, record_id in made}
        before = _snapshot(ta)
        refs: dict[str, Any] = {}
        for kind, record_id in made:
            refs.setdefault(kind, record_id)
        unknown = str(uuid.uuid4())

        for kind, record_id in made:
            if kind in ("usage", "quota"):
                continue
            record = _get(ta, kind, record_id)
            assert record is not None
            if kind == "blueprint":
                refs["blueprint_rec"] = record
            assert _get(tb, kind, record_id) is None
            assert _get(tb, kind, record_id) == _get(tb, kind, unknown)
            results = _denied_changes(tb, kind, record_id, refs)
            assert all(r is None or r is False for r in results), (kind, results)

        assert not (_list_ids(tb) & a_ids)
        assert tb.quotas.get("projects") is None and tb.quotas.get("environments") is None
        assert tb.audit.list() == [] and tb.audit.first_broken_link() is None
        for record_id in a_ids:
            assert tb.audit.list(resource_id=record_id) == []
        assert _snapshot(ta) == before

        # B's own writes stay in B's audit trail, and B's quota or usage never touches A's rows.
        own_quota = tb.quotas.set("projects", 99)
        own_project = tb.projects.create("b-own")
        assert own_quota.id not in a_ids and own_project.id not in a_ids
        b_events = tb.audit.list()
        assert b_events and all(e.tenant_id == ctx_b.tenant_id for e in b_events)
        assert not {e.resource_id for e in b_events} & a_ids
        assert _snapshot(ta) == before
