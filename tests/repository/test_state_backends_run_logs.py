from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from dpe.tenancy import TenantStatus
from dpe_store import ConflictError, TenantSuspendedError
from dpe_store.models import RunAction, SecretRef, StateBackendStatus, StateBackendStrategy
from repo_helpers import make_ctx

CONFIG = {"bucket": "tf-state-example", "lock_table": "tf-lock-example"}


@pytest.fixture
def pg(postgres_url):
    from dpe_store.postgres import PostgresRepository
    repository = PostgresRepository(postgres_url)
    yield repository
    repository.dispose()


def _bound_env(repo, ctx):
    """Environment bound to an account, plus the tenant repository."""
    t = repo.for_tenant(ctx)
    project = t.projects.create("orders")
    secret = SecretRef(backend="aws-secretsmanager", name="role", scope=ctx.tenant_id)
    conn = t.connections.create("aws", "main", secret)
    account = t.accounts.create("aws", "111111111111", conn.id)
    env = t.environments.create(project.id, "dev", account_id=account.id)
    return t, env, account


def _run(t, env):
    bp = t.blueprints.create_version(env.project_id, env.id, [{"type": "object_storage"}])
    return t.runs.create(bp.id, RunAction.plan)


def test_create_get_list_set_status(repo, ctx_a):
    t, env, account = _bound_env(repo, ctx_a)
    backend = t.state_backends.create(env.id, StateBackendStrategy.tenant_account, CONFIG)
    assert backend.tenant_id == ctx_a.tenant_id and backend.account_id == account.id
    assert backend.environment_id == env.id and backend.config == CONFIG
    assert backend.status == StateBackendStatus.pending and backend.verified_at is None
    assert t.state_backends.get(backend.id) == backend
    assert t.state_backends.get_for_environment(env.id) == backend
    assert t.state_backends.list() == [backend]
    active = t.state_backends.set_status(backend.id, StateBackendStatus.active)
    assert active.status == StateBackendStatus.active and active.verified_at is not None
    assert active.config == CONFIG and t.state_backends.get(backend.id) == active
    stamp = datetime(2030, 1, 1, tzinfo=timezone.utc)
    assert t.state_backends.set_status(backend.id, StateBackendStatus.failed, stamp).verified_at == stamp
    actions = [e.action for e in t.audit.list(resource_type="state_backend", resource_id=backend.id)]
    assert actions == ["state_backend.created", "state_backend.status_changed", "state_backend.status_changed"]
    assert t.audit.first_broken_link() is None


def test_missing_and_malformed_ids_look_missing(repo, ctx_a):
    t, env, _ = _bound_env(repo, ctx_a)
    assert t.state_backends.create(str(uuid.uuid4()), StateBackendStrategy.tenant_account) is None
    assert t.state_backends.create("not-a-uuid", StateBackendStrategy.tenant_account) is None
    assert t.state_backends.get("not-a-uuid") is None
    assert t.state_backends.get_for_environment("not-a-uuid") is None
    assert t.state_backends.get_for_environment(env.id) is None
    assert t.state_backends.set_status("not-a-uuid", StateBackendStatus.active) is None


def test_second_backend_for_one_environment_conflicts(repo, ctx_a):
    t, env, _ = _bound_env(repo, ctx_a)
    t.state_backends.create(env.id, StateBackendStrategy.tenant_account, CONFIG)
    with pytest.raises(ConflictError):
        t.state_backends.create(env.id, StateBackendStrategy.platform_managed)
    assert len(t.state_backends.list()) == 1


def test_environment_without_bound_account_conflicts(repo, ctx_a, env_a):
    t = repo.for_tenant(ctx_a)
    with pytest.raises(ConflictError):
        t.state_backends.create(env_a.id, StateBackendStrategy.tenant_account, CONFIG)
    assert t.state_backends.list() == []


@pytest.mark.parametrize("key", ["password", "secret_key", "api_token", "Access_Key"])
def test_secret_looking_config_key_is_rejected(repo, ctx_a, key):
    t, env, _ = _bound_env(repo, ctx_a)
    with pytest.raises(ValueError):
        t.state_backends.create(env.id, StateBackendStrategy.tenant_account, {"bucket": "b", "nested": {key: "x"}})
    assert t.state_backends.list() == []


def test_cross_tenant_backend_access_looks_missing(repo, ctx_a, ctx_b):
    t, env, _ = _bound_env(repo, ctx_a)
    backend = t.state_backends.create(env.id, StateBackendStrategy.tenant_account, CONFIG)
    other = repo.for_tenant(ctx_b).state_backends
    assert other.get(backend.id) is None
    assert other.get_for_environment(env.id) is None
    assert other.list() == []
    assert other.set_status(backend.id, StateBackendStatus.active) is None
    assert other.create(env.id, StateBackendStrategy.tenant_account) is None
    assert t.state_backends.get(backend.id) == backend
    assert t.state_backends.get(backend.id).status == StateBackendStatus.pending


def test_suspended_tenant_cannot_write_backends(repo, ctx_a):
    t, env, _ = _bound_env(repo, ctx_a)
    backend = t.state_backends.create(env.id, StateBackendStrategy.tenant_account, CONFIG)
    repo.platform.tenants.set_status(ctx_a.tenant_id, TenantStatus.suspended)
    with pytest.raises(TenantSuspendedError):
        t.state_backends.set_status(backend.id, StateBackendStatus.active)
    other_env = None
    with pytest.raises(TenantSuspendedError):
        other_env = t.state_backends.create(env.id, StateBackendStrategy.tenant_account)
    assert other_env is None
    assert t.state_backends.get(backend.id).status == StateBackendStatus.pending


def test_run_log_seq_order_after_seq_and_limit(repo, ctx_a):
    t, env, _ = _bound_env(repo, ctx_a)
    run, other_run = _run(t, env), _run(t, env)
    first = t.run_logs.append(run.id, "info", "plan started", {"step": 1})
    assert first.seq == 1 and first.tenant_id == ctx_a.tenant_id and first.fields == {"step": 1}
    for n in range(2, 6):
        assert t.run_logs.append(run.id, "debug", f"line {n}").seq == n
    assert t.run_logs.append(other_run.id, "error", "other run").seq == 1
    assert [r.seq for r in t.run_logs.list(run.id)] == [1, 2, 3, 4, 5]
    assert [r.message for r in t.run_logs.list(run.id, after_seq=3)] == ["line 4", "line 5"]
    assert [r.seq for r in t.run_logs.list(run.id, limit=2)] == [1, 2]
    assert [r.seq for r in t.run_logs.list(run.id, after_seq=1, limit=2)] == [2, 3]
    assert t.run_logs.list(run.id, after_seq=5) == []
    assert [r.message for r in t.run_logs.list(other_run.id)] == ["other run"]
    assert t.audit.list(resource_type="run_log") == []


def test_run_log_rejects_unknown_level(repo, ctx_a):
    t, env, _ = _bound_env(repo, ctx_a)
    run = _run(t, env)
    with pytest.raises(ValueError):
        t.run_logs.append(run.id, "fatal", "x")
    assert t.run_logs.list(run.id) == []


def test_run_log_cross_tenant_looks_missing(repo, ctx_a, ctx_b):
    t, env, _ = _bound_env(repo, ctx_a)
    run = _run(t, env)
    t.run_logs.append(run.id, "info", "hello")
    other = repo.for_tenant(ctx_b).run_logs
    assert other.append(run.id, "info", "intruder") is None
    assert other.append("not-a-uuid", "info", "x") is None
    assert other.list(run.id) == []
    assert [r.message for r in t.run_logs.list(run.id)] == ["hello"]


def test_suspended_tenant_can_still_append_logs(repo, ctx_a):
    t, env, _ = _bound_env(repo, ctx_a)
    run = _run(t, env)
    repo.platform.tenants.set_status(ctx_a.tenant_id, TenantStatus.suspended)
    assert t.run_logs.append(run.id, "warning", "while suspended").seq == 1
    assert [r.message for r in t.run_logs.list(run.id)] == ["while suspended"]


def test_postgres_app_role_cannot_update_or_delete_run_logs(pg):
    repo, ctx_a = pg, make_ctx(pg, "logs-grants")
    t, env, _ = _bound_env(repo, ctx_a)
    run = _run(t, env)
    t.run_logs.append(run.id, "info", "kept")
    for sql in ("UPDATE run_logs SET message = 'x'", "DELETE FROM run_logs"):
        with pytest.raises(DBAPIError, match="permission denied"):
            with repo.engine.begin() as conn:
                conn.execute(text("SET LOCAL ROLE dpe_app"))
                conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": ctx_a.tenant_id})
                conn.execute(text(sql))
    assert [r.message for r in t.run_logs.list(run.id)] == ["kept"]


def test_postgres_rls_hides_other_tenants_rows(pg):
    repo, ctx_a = pg, make_ctx(pg, "rls-owner")
    t, env, _ = _bound_env(repo, ctx_a)
    t.state_backends.create(env.id, StateBackendStrategy.tenant_account, CONFIG)
    t.run_logs.append(_run(t, env).id, "info", "x")
    other = make_ctx(repo, "rls-other")
    for table in ("state_backends", "run_logs", "jobs"):
        with repo.engine.begin() as conn:
            conn.execute(text("SET LOCAL ROLE dpe_app"))
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": other.tenant_id})
            assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0
