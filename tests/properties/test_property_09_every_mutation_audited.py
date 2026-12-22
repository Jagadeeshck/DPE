"""Property 9: every mutation appends exactly one audit event and the per-tenant hash chain stays valid."""
from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dpe.tenancy import ActorType
from dpe_store import ConflictError, ImmutableRecordError
from dpe_store.models import (
    RUN_TRANSITIONS,
    TERMINAL_RUN_STATUSES,
    ApprovalDecision,
    ApprovalType,
    ConnectionStatus,
    EnvironmentType,
    IncidentState,
    RunAction,
    RunStatus,
    SecretRef,
)

from core_support import BACKENDS, PROPERTY_SETTINGS, names, new_ctx, open_repo

# Feature: dpe-multitenant-platform, Property 9: Every mutation is audited

MUTATIONS = [
    "workspace_create", "workspace_update", "workspace_delete", "project_create", "project_update",
    "project_delete", "environment_create", "environment_update", "environment_delete", "environment_bind_account",
    "blueprint_create", "run_create", "run_transition", "run_update", "approval_create", "approval_decide",
    "connection_create", "connection_set_status", "account_create", "account_set_status", "incident_create",
    "incident_set_state", "quota_set", "usage_record",
]
# Calls that change nothing, or are rejected, and so must append no event.
SILENT = ["read_everything", "noop_workspace_update", "noop_environment_update", "unknown_id_changes",
          "rejected_project_delete", "rejected_terminal_run_change", "rejected_second_decision", "agent_task_writes"]

# Every example first builds one of each parent resource, so the later random steps rarely find nothing to act on.
SETUP = [(op, 0, "user", "setup") for op in (
    "workspace_create", "project_create", "environment_create", "blueprint_create", "run_create", "approval_create",
    "connection_create", "account_create", "incident_create")]

steps = st.lists(st.tuples(st.sampled_from(MUTATIONS + SILENT), st.integers(0, 50),
                           st.sampled_from(["user", "agent", "system"]), names), min_size=1, max_size=30)


def _pick(items: list[Any], n: int):
    return items[n % len(items)] if items else None


def _apply(t, op: str, n: int, label: str, i: int):
    """Run one operation. Returns (resource_type, resource_id) for the event it must append, or None for none."""
    uniq = f"{label}#{i}"
    if op == "workspace_create":
        return "workspace", t.workspaces.create(uniq).id
    if op == "workspace_update":
        ws = _pick(t.workspaces.list(), n)
        return ws and ("workspace", t.workspaces.update(ws.id, name=uniq, description=f"d{i}").id)
    if op == "workspace_delete":
        free = [w for w in t.workspaces.list() if not t.projects.list(w.id)]
        ws = _pick(free, n)
        if ws is None:
            return None
        assert t.workspaces.delete(ws.id) is True
        return "workspace", ws.id
    if op == "project_create":
        ws = _pick(t.workspaces.list() + [None], n)
        return "project", t.projects.create(uniq, workspace_id=ws.id if ws else None).id
    if op == "project_update":
        project = _pick(t.projects.list(), n)
        return project and ("project", t.projects.update(project.id, name=uniq).id)
    if op == "project_delete":
        free = [p for p in t.projects.list() if not t.environments.list(p.id)]
        project = _pick(free, n)
        if project is None:
            return None
        assert t.projects.delete(project.id) is True
        return "project", project.id
    if op == "environment_create":
        project = _pick(t.projects.list(), n)
        return project and ("environment", t.environments.create(project.id, f"env-{i}", EnvironmentType.test).id)
    if op == "environment_update":
        env = _pick(t.environments.list(), n)
        return env and ("environment", t.environments.update(env.id, name=f"env-{i}", region=f"r{i}").id)
    if op == "environment_delete":
        free = [e for e in t.environments.list() if not t.blueprints.versions(e.id) and not t.runs.list(e.id)]
        env = _pick(free, n)
        if env is None:
            return None
        assert t.environments.delete(env.id) is True
        return "environment", env.id
    if op == "environment_bind_account":
        env = _pick([e for e in t.environments.list() if e.account_id is None], n)
        account = _pick(t.accounts.list(), n)
        if env is None or account is None:
            return None
        return "environment", t.environments.bind_account(env.id, account.id).id
    if op == "blueprint_create":
        env = _pick(t.environments.list(), n)
        return env and ("blueprint", t.blueprints.create_version(env.project_id, env.id, [{"type": "rdbms"}]).id)
    if op == "run_create":
        blueprint = _pick([b for e in t.environments.list() for b in t.blueprints.versions(e.id)], n)
        return blueprint and ("deployment_run", t.runs.create(blueprint.id, RunAction.plan).id)
    if op == "run_transition":
        run = _pick([r for r in t.runs.list() if r.status not in TERMINAL_RUN_STATUSES], n)
        if run is None:
            return None
        status = _pick(sorted(RUN_TRANSITIONS[run.status], key=lambda s: s.value), n)
        return "deployment_run", t.runs.transition(run.id, status).id
    if op == "run_update":
        run = _pick([r for r in t.runs.list() if r.status not in TERMINAL_RUN_STATUSES], n)
        return run and ("deployment_run", t.runs.update(run.id, outputs={"step": i}).id)
    if op == "approval_create":
        run = _pick(t.runs.list(), n)
        return run and ("approval", t.approvals.create(run.id, ApprovalType.apply).id)
    if op == "approval_decide":
        approval = _pick([a for a in t.approvals.list() if a.decision == ApprovalDecision.pending], n)
        decision = ApprovalDecision.approved if n % 2 else ApprovalDecision.rejected
        return approval and ("approval", t.approvals.decide(approval.id, decision, uniq).id)
    if op == "connection_create":
        secret = SecretRef(backend="aws-secretsmanager", name=f"ref-{i}", scope=t.ctx.tenant_id)
        return "connection", t.connections.create("aws", uniq, secret).id
    if op == "connection_set_status":
        conn = _pick(t.connections.list(), n)
        status = _pick(list(ConnectionStatus), n)
        return conn and ("connection", t.connections.set_status(conn.id, status).id)
    if op == "account_create":
        conn = _pick(t.connections.list(), n)
        return conn and ("tenant_account", t.accounts.create("aws", f"unit-test-ext-{i}", conn.id).id)
    if op == "account_set_status":
        account = _pick(t.accounts.list(), n)
        status = _pick(list(ConnectionStatus), n)
        return account and ("tenant_account", t.accounts.set_status(account.id, status).id)
    if op == "incident_create":
        return "incident", t.incidents.create("low", uniq).id
    if op == "incident_set_state":
        incident = _pick(t.incidents.list(), n)
        state = _pick(list(IncidentState), n)
        return incident and ("incident", t.incidents.set_state(incident.id, state).id)
    if op == "quota_set":
        return "quota", t.quotas.set(("projects", "environments", "concurrent_runs")[n % 3], n).id
    if op == "usage_record":
        return "usage_record", t.usage.record("deploy_minutes", float(n)).id
    return _apply_silent(t, op, n, label, i)


def _apply_silent(t, op: str, n: int, label: str, i: int) -> None:
    if op == "read_everything":
        for repo in (t.workspaces, t.projects, t.environments, t.runs, t.approvals, t.connections, t.accounts,
                     t.incidents, t.agent_tasks):
            for record in repo.list():
                assert repo.get(record.id) == record
        t.usage.list()
        t.quotas.list()
        t.audit.list()
        t.audit.first_broken_link()
    elif op == "noop_workspace_update":
        ws = _pick(t.workspaces.list(), n)
        assert ws is None or t.workspaces.update(ws.id) == ws
    elif op == "noop_environment_update":
        env = _pick(t.environments.list(), n)
        assert env is None or t.environments.update(env.id) == env
    elif op == "unknown_id_changes":
        missing = "00000000-0000-0000-0000-000000000000"
        assert t.workspaces.update(missing, name="x") is None and t.workspaces.delete(missing) is False
        assert t.projects.update(missing, name="x") is None and t.projects.delete(missing) is False
        assert t.runs.transition(missing, RunStatus.running) is None
        assert t.approvals.decide(missing, ApprovalDecision.approved) is None
        assert t.incidents.set_state(missing, IncidentState.resolved) is None
    elif op == "rejected_project_delete":
        busy = _pick([p for p in t.projects.list() if t.environments.list(p.id)], n)
        if busy is not None:
            with pytest.raises(ConflictError):
                t.projects.delete(busy.id)
    elif op == "rejected_terminal_run_change":
        run = _pick([r for r in t.runs.list() if r.status in TERMINAL_RUN_STATUSES], n)
        if run is not None:
            with pytest.raises(ImmutableRecordError):
                t.runs.update(run.id, error="late")
    elif op == "rejected_second_decision":
        approval = _pick([a for a in t.approvals.list() if a.decision != ApprovalDecision.pending], n)
        if approval is not None:
            with pytest.raises(ImmutableRecordError):
                t.approvals.decide(approval.id, ApprovalDecision.approved)
    elif op == "agent_task_writes":
        task = t.agent_tasks.create("architecture", {"step": i})
        assert t.agent_tasks.update(task.id, status="succeeded", output={"ok": True}) is not None
    return None


@pytest.mark.parametrize("backend", BACKENDS)
@PROPERTY_SETTINGS
@given(plan=steps)
def test_every_mutation_appends_exactly_one_audit_event(backend, plan):
    with open_repo(backend) as repo:
        base = new_ctx(repo)
        actors = {
            "user": dataclasses.replace(base, actor_type=ActorType.user, user_id="prop-user"),
            "agent": dataclasses.replace(base, actor_type=ActorType.agent, user_id="prop-agent"),
            "system": dataclasses.replace(base, actor_type=ActorType.system, user_id="prop-system"),
        }
        view = repo.for_tenant(base)
        for i, (op, n, actor, label) in enumerate(SETUP + plan):
            t = repo.for_tenant(actors[actor])
            before = view.audit.list()
            expected = _apply(t, op, n, label, i)
            after = view.audit.list()
            if expected is None:
                assert after == before, op
                continue
            assert len(after) == len(before) + 1 and after[:-1] == before, op
            event = after[-1]
            assert (event.resource_type, event.resource_id) == expected, op
            assert (event.actor_type, event.actor_id) == (actors[actor].actor_type, actors[actor].user_id)
            assert event.tenant_id == base.tenant_id and event.created_at is not None and event.action
            assert event.seq == (before[-1].seq + 1 if before else 1)
        assert view.audit.first_broken_link() is None
        events = view.audit.list()
        assert [e.seq for e in events] == list(range(1, len(events) + 1))
