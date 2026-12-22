from __future__ import annotations

import dataclasses

import pytest

from dpe.tenancy import TenantStatus
from dpe_store import TenantSuspendedError
from dpe_store.models import ApprovalType, RunAction, SecretRef


def test_records_take_tenant_from_context(repo, ctx_a):
    project = repo.for_tenant(ctx_a).projects.create("orders")
    assert project.tenant_id == ctx_a.tenant_id


def test_cross_tenant_read_update_delete_look_like_missing(repo, ctx_a, ctx_b):
    project = repo.for_tenant(ctx_a).projects.create("orders")
    other = repo.for_tenant(ctx_b)

    assert other.projects.get(project.id) is None
    assert other.projects.get(project.id) == other.projects.get("does-not-exist")
    assert other.projects.list() == []
    assert other.projects.update(project.id, name="stolen") is None
    assert other.projects.delete(project.id) is False
    assert repo.for_tenant(ctx_a).projects.get(project.id).name == "orders"


def test_cannot_attach_to_another_tenants_parent(repo, ctx_a, ctx_b, env_a):
    other = repo.for_tenant(ctx_b)
    assert other.environments.create(env_a.project_id, "prod") is None
    assert other.blueprints.create_version(env_a.project_id, env_a.id, []) is None


def test_runs_and_approvals_are_tenant_bound(repo, ctx_a, ctx_b, env_a):
    t = repo.for_tenant(ctx_a)
    bp = t.blueprints.create_version(env_a.project_id, env_a.id, [{"type": "streaming"}])
    run = t.runs.create(bp.id, RunAction.plan)
    approval = t.approvals.create(run.id, ApprovalType.apply)

    other = repo.for_tenant(ctx_b)
    assert other.runs.create(bp.id, RunAction.plan) is None
    assert other.runs.get(run.id) is None
    assert other.approvals.get(approval.id) is None
    assert other.approvals.create(run.id, ApprovalType.apply) is None


def test_audit_list_returns_only_own_tenant(repo, ctx_a, ctx_b):
    repo.for_tenant(ctx_a).projects.create("a-project")
    repo.for_tenant(ctx_b).projects.create("b-project")
    events = repo.for_tenant(ctx_b).audit.list()
    assert events and all(e.tenant_id == ctx_b.tenant_id for e in events)


def test_suspended_tenant_cannot_write_but_can_read(repo, ctx_a):
    t = repo.for_tenant(ctx_a)
    project = t.projects.create("orders")
    repo.platform.tenants.set_status(ctx_a.tenant_id, TenantStatus.suspended)

    with pytest.raises(TenantSuspendedError):
        t.projects.create("new")
    assert t.projects.get(project.id) is not None

    suspended_ctx = dataclasses.replace(ctx_a, tenant_status=TenantStatus.suspended)
    with pytest.raises(TenantSuspendedError):
        repo.for_tenant(suspended_ctx).workspaces.create("ws")


def test_connection_secret_ref_must_belong_to_tenant(repo, ctx_a, ctx_b):
    t = repo.for_tenant(ctx_a)
    foreign = SecretRef(backend="aws-secretsmanager", name="dpe/conn", scope=ctx_b.tenant_id)
    with pytest.raises(Exception):
        t.connections.create("aws", "main", foreign)
    own = SecretRef(backend="aws-secretsmanager", name="dpe/conn", scope=ctx_a.tenant_id)
    assert t.connections.create("aws", "main", own).secret_ref == own


def test_secret_ref_has_no_value_field():
    with pytest.raises(ValueError):
        SecretRef(backend="env", name="X", scope="t", value="not-allowed")
