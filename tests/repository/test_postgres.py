"""PostgreSQL-only checks: row-level security, grants, DB-level immutability and the migration itself."""
from __future__ import annotations

import uuid

import pytest
from dpe.tenancy import Role, TenantContext
from dpe_store.models import RunAction, RunStatus
from dpe_store.protocol import UnknownTenantError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from repo_helpers import make_ctx


@pytest.fixture
def pg(postgres_url):
    from dpe_store.postgres import PostgresRepository

    repository = PostgresRepository(postgres_url)
    yield repository
    repository.dispose()


def _as_app(pg, tenant_id: str | None, sql: str, params: dict | None = None):
    """Run raw SQL as the application role, the way the repository does, but without its explicit filters."""
    with pg.engine.begin() as conn:
        conn.execute(text("SET LOCAL ROLE dpe_app"))
        if tenant_id is not None:
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id})
        return conn.execute(text(sql), params or {}).all()


def test_rls_hides_other_tenants_without_repository_filters(pg):
    a, b = make_ctx(pg, "rls-a"), make_ctx(pg, "rls-b")
    pg.for_tenant(a).projects.create("a-project")
    pg.for_tenant(b).projects.create("b-project")
    rows = _as_app(pg, a.tenant_id, "SELECT tenant_id::text FROM projects")
    assert rows and {r[0] for r in rows} == {a.tenant_id}
    assert _as_app(pg, None, "SELECT * FROM projects") == []
    assert _as_app(pg, None, "SELECT * FROM audit_events") == []


def test_rls_hides_other_tenants_agent_tasks(pg):
    a, b = make_ctx(pg, "rls-at-a"), make_ctx(pg, "rls-at-b")
    task = pg.for_tenant(a).agent_tasks.create("iac", {})
    pg.for_tenant(b).agent_tasks.create("iac", {})
    rows = _as_app(pg, a.tenant_id, "SELECT id::text, tenant_id::text FROM agent_tasks")
    assert rows == [(task.id, a.tenant_id)]
    assert _as_app(pg, None, "SELECT * FROM agent_tasks") == []
    with pytest.raises(DBAPIError):
        _as_app(pg, a.tenant_id, "DELETE FROM agent_tasks")


def test_rls_rejects_insert_for_another_tenant(pg):
    a, b = make_ctx(pg, "rls-c"), make_ctx(pg, "rls-d")
    with pytest.raises(DBAPIError):
        _as_app(pg, a.tenant_id, "INSERT INTO workspaces (id, tenant_id, name, created_at) "
                                 "VALUES (:id, :t, 'x', now())", {"id": str(uuid.uuid4()), "t": b.tenant_id})


@pytest.mark.parametrize("sql", [
    "UPDATE audit_events SET action = 'x'",
    "DELETE FROM audit_events",
    "UPDATE blueprints SET version = 99",
    "DELETE FROM blueprints",
    "SELECT * FROM memberships",
    "SELECT * FROM users",
])
def test_app_role_lacks_privileges(pg, sql):
    ctx = make_ctx(pg, "grants")
    pg.for_tenant(ctx).projects.create("p")
    with pytest.raises(DBAPIError, match="permission denied"):
        _as_app(pg, ctx.tenant_id, sql)


def test_database_rejects_changes_to_terminal_runs(pg):
    ctx = make_ctx(pg, "terminal")
    t = pg.for_tenant(ctx)
    env = t.environments.create(t.projects.create("p").id, "dev")
    run = t.runs.create(t.blueprints.create_version(env.project_id, env.id, []).id, RunAction.plan)
    t.runs.transition(run.id, RunStatus.running)
    t.runs.transition(run.id, RunStatus.succeeded)
    with pytest.raises(DBAPIError, match="terminal runs are immutable"):
        _as_app(pg, ctx.tenant_id, "UPDATE deployment_runs SET error = 'x'")


def test_platform_memberships_are_per_user_across_tenants(pg):
    a, b = make_ctx(pg, "m-a"), make_ctx(pg, "m-b")
    user = pg.platform.users.create(f"{uuid.uuid4()}@example.test")
    pg.platform.users.add_membership(a.tenant_id, user.id, Role.admin)
    pg.platform.users.add_membership(b.tenant_id, user.id, Role.viewer)
    assert {m.tenant_id for m in pg.platform.users.memberships(user.id)} == {a.tenant_id, b.tenant_id}


def test_context_with_unknown_tenant_cannot_write(pg):
    ghost = TenantContext(tenant_id=str(uuid.uuid4()), user_id="ghost", role=Role.admin)
    with pytest.raises(UnknownTenantError):
        pg.for_tenant(ghost).projects.create("p")
    with pytest.raises(UnknownTenantError):
        pg.for_tenant(ghost).audit.append("test.event", "thing", "1")


def test_app_role_sees_only_its_own_tenant_row(pg):
    a, b = make_ctx(pg, "t-a"), make_ctx(pg, "t-b")
    assert [r[0] for r in _as_app(pg, a.tenant_id, "SELECT id::text FROM tenants")] == [a.tenant_id]
    assert _as_app(pg, None, "SELECT id::text FROM tenants") == []
    assert {a.tenant_id, b.tenant_id} <= {t.id for t in pg.platform.tenants.list()}


def test_owner_cannot_modify_or_truncate_audit_rows(pg):
    ctx = make_ctx(pg, "owner-audit")
    pg.for_tenant(ctx).projects.create("p")
    for sql in ("UPDATE audit_events SET action = 'x'", "DELETE FROM audit_events", "TRUNCATE audit_events"):
        with pytest.raises(DBAPIError, match="append-only"):
            with pg.engine.begin() as conn:
                conn.execute(text(sql))
    assert pg.for_tenant(ctx).audit.first_broken_link() is None


def test_migrations_apply_to_an_empty_database_and_reverse(postgres_url):
    from dpe_store.migrate import downgrade, upgrade

    url = make_url(postgres_url)
    name = f"dpe_mig_{uuid.uuid4().hex[:12]}"
    admin = create_engine(url.set(drivername="postgresql+pg8000"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        target = url.set(database=name).render_as_string(hide_password=False)
        upgrade(target)
        engine = create_engine(url.set(drivername="postgresql+pg8000", database=name))
        with engine.connect() as conn:
            tables = {r[0] for r in conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))}
            rls = {r[0] for r in conn.execute(text("SELECT relname FROM pg_class WHERE relforcerowsecurity"))}
            triggers = {r[0] for r in conn.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal"))}
            unindexed = conn.execute(text(
                "SELECT t.table_name FROM information_schema.columns t WHERE t.column_name = 'tenant_id' "
                "AND t.is_nullable = 'NO' AND t.table_schema = 'public' AND NOT EXISTS (SELECT 1 FROM pg_indexes i "
                "WHERE i.tablename = t.table_name AND i.indexdef LIKE '%(tenant_id)%')")).all()
        engine.dispose()
        assert {"tenants", "audit_events", "deployment_runs", "agent_tasks", "alembic_version"} <= tables
        assert {"projects", "audit_events", "memberships", "quotas", "tenants", "agent_tasks"} <= rls
        assert {"audit_events_append_only", "audit_events_no_truncate"} <= triggers
        assert unindexed == []
        downgrade(target, "base")
        upgrade(target)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.mark.parametrize("table, privilege, allowed", [
    ("workspaces", "UPDATE", True),
    ("workspaces", "DELETE", True),
    ("environments", "UPDATE", True),
    ("environments", "DELETE", True),
    ("blueprints", "UPDATE", False),
    ("blueprints", "DELETE", False),
    ("audit_events", "DELETE", False),
    ("deployment_runs", "DELETE", False),
])
def test_workspace_and_environment_grants_are_exactly_those_of_migration_0004(pg, table, privilege, allowed):
    with pg.engine.connect() as conn:
        got = conn.execute(text("SELECT has_table_privilege('dpe_app', :t, :p)"), {"t": table, "p": privilege}).scalar()
    assert got is allowed
