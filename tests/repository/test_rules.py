from __future__ import annotations

import pytest

from dpe.tenancy import TenantStatus
from dpe_store import ConflictError, ImmutableRecordError, InvalidTransitionError, TenantSuspendedError
from dpe_store.models import (
    ApprovalDecision,
    ApprovalType,
    ConnectionStatus,
    EnvironmentType,
    RunAction,
    RunStatus,
    SecretRef,
)


def _run(repo, ctx, env):
    t = repo.for_tenant(ctx)
    bp = t.blueprints.create_version(env.project_id, env.id, [{"type": "rdbms"}])
    return t, t.runs.create(bp.id, RunAction.plan)


def test_blueprint_versions_increase_and_old_versions_stay(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    v1 = t.blueprints.create_version(env_a.project_id, env_a.id, [{"type": "streaming"}])
    v2 = t.blueprints.create_version(env_a.project_id, env_a.id, [{"type": "search"}])
    assert (v1.version, v2.version) == (1, 2)
    assert t.blueprints.get_version(env_a.id, 1) == v1
    assert t.blueprints.latest(env_a.id) == v2


def test_blueprint_must_match_project_of_environment(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    other_project = t.projects.create("other")
    assert t.blueprints.create_version(other_project.id, env_a.id, []) is None


def test_run_copies_blueprint_identity(repo, ctx_a, env_a):
    _, run = _run(repo, ctx_a, env_a)
    assert run.environment_id == env_a.id and run.blueprint_version == 1
    assert run.requested_by == ctx_a.user_id and run.status == RunStatus.queued


def test_run_lifecycle_and_terminal_immutability(repo, ctx_a, env_a):
    t, run = _run(repo, ctx_a, env_a)
    running = t.runs.transition(run.id, RunStatus.running)
    assert running.attempts == 1
    done = t.runs.transition(run.id, RunStatus.succeeded, outputs={"endpoint": "db.internal"})
    assert done.outputs == {"endpoint": "db.internal"}

    with pytest.raises(ImmutableRecordError):
        t.runs.transition(run.id, RunStatus.failed)
    with pytest.raises(ImmutableRecordError):
        t.runs.update(run.id, error="late change")
    assert t.runs.get(run.id) == done


def test_invalid_run_transition_changes_nothing(repo, ctx_a, env_a):
    t, run = _run(repo, ctx_a, env_a)
    with pytest.raises(InvalidTransitionError):
        t.runs.transition(run.id, RunStatus.succeeded)
    assert t.runs.get(run.id) == run


def test_run_fields_outside_allowlist_are_rejected(repo, ctx_a, env_a):
    t, run = _run(repo, ctx_a, env_a)
    with pytest.raises(ValueError):
        t.runs.update(run.id, tenant_id="other")


def test_approval_is_decided_once_by_context_user(repo, ctx_a, env_a):
    t, run = _run(repo, ctx_a, env_a)
    approval = t.approvals.create(run.id, ApprovalType.apply)
    decided = t.approvals.decide(approval.id, ApprovalDecision.approved, "ok")
    assert decided.approver == ctx_a.user_id and decided.decided_at is not None
    with pytest.raises(ImmutableRecordError):
        t.approvals.decide(approval.id, ApprovalDecision.rejected)


def test_environment_binds_to_one_account(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    conn = t.connections.create("aws", "main", SecretRef(backend="aws-secretsmanager", name="r", scope=ctx_a.tenant_id))
    first = t.accounts.create("aws", "111111111111", conn.id)
    second = t.accounts.create("aws", "222222222222", conn.id)
    assert t.environments.bind_account(env_a.id, first.id).account_id == first.id
    assert t.environments.bind_account(env_a.id, first.id).account_id == first.id
    with pytest.raises(ConflictError):
        t.environments.bind_account(env_a.id, second.id)


def test_account_provider_must_match_connection(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    conn = t.connections.create("gcp", "main", SecretRef(backend="gcp-secretmanager", name="r", scope=ctx_a.tenant_id))
    assert t.accounts.create("aws", "111111111111", conn.id) is None
    assert t.connections.set_status(conn.id, ConnectionStatus.active).verified_at is not None


def test_project_with_environments_cannot_be_deleted(repo, ctx_a, env_a):
    with pytest.raises(ConflictError):
        repo.for_tenant(ctx_a).projects.delete(env_a.project_id)


def test_quota_set_is_an_upsert(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    first = t.quotas.set("projects", 5)
    second = t.quotas.set("projects", 10)
    assert first.id == second.id and t.quotas.get("projects").limit == 10 and len(t.quotas.list()) == 1


def _actions(t, resource_id):
    return [e.action for e in t.audit.list(resource_id=resource_id)]


def test_workspace_update_and_delete_append_audit(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    ws = t.workspaces.create("old", "d")
    updated = t.workspaces.update(ws.id, name="new", description="changed")
    assert (updated.name, updated.description) == ("new", "changed") and t.workspaces.get(ws.id) == updated
    assert t.workspaces.delete(ws.id) is True
    assert t.workspaces.get(ws.id) is None and t.workspaces.delete(ws.id) is False
    assert _actions(t, ws.id) == ["workspace.created", "workspace.updated", "workspace.deleted"]
    assert t.audit.first_broken_link() is None


def test_workspace_with_projects_cannot_be_deleted_and_rejects_unknown_fields(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    ws = t.workspaces.create("ws")
    t.projects.create("p", workspace_id=ws.id)
    with pytest.raises(ConflictError, match="workspace has projects"):
        t.workspaces.delete(ws.id)
    with pytest.raises(ValueError):
        t.workspaces.update(ws.id, owner="someone")
    assert t.workspaces.get(ws.id) == ws


def test_environment_update_and_delete_append_audit(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    updated = t.environments.update(env_a.id, name="prod", type=EnvironmentType.production, region="eu-west-1")
    assert (updated.name, updated.type, updated.region) == ("prod", EnvironmentType.production, "eu-west-1")
    assert t.environments.get(env_a.id) == updated
    assert t.environments.delete(env_a.id) is True
    assert t.environments.get(env_a.id) is None and t.environments.delete(env_a.id) is False
    assert _actions(t, env_a.id) == ["environment.created", "environment.updated", "environment.deleted"]


def test_environment_rename_to_a_taken_name_conflicts_but_keeping_the_name_is_fine(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    other = t.environments.create(env_a.project_id, "stage")
    with pytest.raises(ConflictError, match="environment name already used in project"):
        t.environments.update(other.id, name=env_a.name)
    assert t.environments.update(other.id, name="stage", region="us-east-1").region == "us-east-1"
    assert t.environments.get(other.id).name == "stage"
    with pytest.raises(ValueError):
        t.environments.update(other.id, project_id="x")


def test_update_with_no_changes_returns_the_record_without_an_audit_event(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    ws = t.workspaces.create("ws")
    assert t.workspaces.update(ws.id) == ws
    assert t.environments.update(env_a.id) == env_a
    assert _actions(t, ws.id) == ["workspace.created"]
    assert _actions(t, env_a.id) == ["environment.created"]
    assert t.workspaces.update("00000000-0000-0000-0000-000000000000") is None


def test_environment_with_blueprints_or_runs_cannot_be_deleted(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    t.blueprints.create_version(env_a.project_id, env_a.id, [])
    with pytest.raises(ConflictError, match="environment has blueprints or runs"):
        t.environments.delete(env_a.id)
    assert t.environments.get(env_a.id) == env_a


def test_cross_tenant_workspace_and_environment_changes_look_like_missing(repo, ctx_a, ctx_b, env_a):
    t = repo.for_tenant(ctx_a)
    ws = t.workspaces.create("ws")
    other = repo.for_tenant(ctx_b)
    assert other.workspaces.update(ws.id, name="stolen") is None and other.workspaces.delete(ws.id) is False
    assert other.environments.update(env_a.id, name="stolen") is None and other.environments.delete(env_a.id) is False
    assert t.workspaces.get(ws.id) == ws and t.environments.get(env_a.id) == env_a
    assert other.audit.list() == []


def test_suspended_tenant_cannot_update_or_delete_workspaces_and_environments(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    ws = t.workspaces.create("ws")
    repo.platform.tenants.set_status(ctx_a.tenant_id, TenantStatus.suspended)
    with pytest.raises(TenantSuspendedError):
        t.workspaces.update(ws.id, name="x")
    with pytest.raises(TenantSuspendedError):
        t.workspaces.delete(ws.id)
    with pytest.raises(TenantSuspendedError):
        t.environments.update(env_a.id, name="x")
    with pytest.raises(TenantSuspendedError):
        t.environments.delete(env_a.id)
