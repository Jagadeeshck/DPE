from __future__ import annotations

import pytest

from dpe_store import ConflictError, ImmutableRecordError, InvalidTransitionError
from dpe_store.models import ApprovalDecision, ApprovalType, ConnectionStatus, RunAction, RunStatus, SecretRef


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
