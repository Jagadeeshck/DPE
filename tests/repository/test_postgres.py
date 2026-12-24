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


GOVERNANCE_TABLES = {"governance_profiles", "promotion_paths", "change_requests", "review_tasks", "freezes",
                     "integrations", "implementation_packages", "evidence_bundles", "drift_findings"}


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
        assert GOVERNANCE_TABLES <= tables and GOVERNANCE_TABLES <= rls
        assert {"audit_events_append_only", "audit_events_no_truncate", "change_requests_terminal"} <= triggers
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


@pytest.mark.parametrize("table, privilege, allowed", [
    ("change_requests", "UPDATE", True),
    ("governance_profiles", "UPDATE", True),
    ("implementation_packages", "UPDATE", True),
    ("freezes", "INSERT", True),
    ("freezes", "UPDATE", False),
    ("evidence_bundles", "UPDATE", False),
    ("drift_findings", "UPDATE", False),
    ("change_requests", "DELETE", False),
    ("review_tasks", "DELETE", False),
    ("integrations", "DELETE", False),
    ("evidence_bundles", "DELETE", False),
])
def test_governance_grants_are_exactly_those_of_migration_0007(pg, table, privilege, allowed):
    with pg.engine.connect() as conn:
        got = conn.execute(text("SELECT has_table_privilege('dpe_app', :t, :p)"), {"t": table, "p": privilege}).scalar()
    assert got is allowed


def test_governance_tables_have_forced_rls_and_tenant_id(pg):
    with pg.engine.connect() as conn:
        forced = {r[0] for r in conn.execute(text("SELECT relname FROM pg_class WHERE relforcerowsecurity"))}
        with_tenant = {r[0] for r in conn.execute(text(
            "SELECT table_name FROM information_schema.columns WHERE column_name = 'tenant_id' "
            "AND is_nullable = 'NO' AND table_schema = 'public'"))}
    assert GOVERNANCE_TABLES <= forced and GOVERNANCE_TABLES <= with_tenant


def test_rls_hides_other_tenants_change_requests(pg):
    a, b = make_ctx(pg, "rls-cr-a"), make_ctx(pg, "rls-cr-b")
    rows = {}
    for ctx in (a, b):
        t = pg.for_tenant(ctx)
        env = t.environments.create(t.projects.create("p").id, "dev")
        bp = t.blueprints.create_version(env.project_id, env.id, [])
        plan = t.runs.create(bp.id, RunAction.plan)
        rows[ctx.tenant_id] = t.change_requests.create(env.id, plan.id, bp.version, {}).id
    assert _as_app(pg, a.tenant_id, "SELECT id::text FROM change_requests") == [(rows[a.tenant_id],)]
    assert _as_app(pg, None, "SELECT * FROM change_requests") == []


def test_database_rejects_changes_to_terminal_change_requests(pg):
    from dpe_store.models import ChangeRequestState
    ctx = make_ctx(pg, "terminal-cr")
    t = pg.for_tenant(ctx)
    env = t.environments.create(t.projects.create("p").id, "dev")
    bp = t.blueprints.create_version(env.project_id, env.id, [])
    plan = t.runs.create(bp.id, RunAction.plan)
    cr = t.change_requests.create(env.id, plan.id, bp.version, {})
    t.change_requests.close(cr.id, ChangeRequestState.failed, None, None)
    with pytest.raises(DBAPIError, match="terminal change requests are immutable"):
        _as_app(pg, ctx.tenant_id, "UPDATE change_requests SET reason = 'x'")


HARDENING_TABLES = {"triage_records", "access_notices", "webhook_audit_throttle"}


def test_hardening_tables_have_forced_rls_tenant_id_and_expected_grants(pg):
    with pg.engine.connect() as conn:
        forced = {r[0] for r in conn.execute(text("SELECT relname FROM pg_class WHERE relforcerowsecurity"))}
        with_tenant = {r[0] for r in conn.execute(text(
            "SELECT table_name FROM information_schema.columns WHERE column_name = 'tenant_id' "
            "AND is_nullable = 'NO' AND table_schema = 'public'"))}
        privileges = {(t, p): conn.execute(text("SELECT has_table_privilege('dpe_app', :t, :p)"),
                                           {"t": t, "p": p}).scalar()
                      for t in HARDENING_TABLES for p in ("SELECT", "INSERT", "UPDATE", "DELETE")}
    assert HARDENING_TABLES <= forced and HARDENING_TABLES <= with_tenant
    assert all(privileges[(t, p)] for t in HARDENING_TABLES for p in ("SELECT", "INSERT", "UPDATE"))
    assert privileges[("triage_records", "DELETE")] and privileges[("webhook_audit_throttle", "DELETE")]
    assert privileges[("access_notices", "DELETE")] is False


def test_rls_hides_other_tenants_triage_and_notices(pg):
    a, b = make_ctx(pg, "rls-h-a"), make_ctx(pg, "rls-h-b")
    ids = {}
    for ctx in (a, b):
        t = pg.for_tenant(ctx)
        incident = t.incidents.create("low", "x")
        ids[ctx.tenant_id] = t.triage.reserve(incident.id)[0].id
    assert _as_app(pg, a.tenant_id, "SELECT id::text FROM triage_records") == [(ids[a.tenant_id],)]
    assert _as_app(pg, None, "SELECT * FROM triage_records") == []
    assert _as_app(pg, None, "SELECT * FROM access_notices") == []
    with pytest.raises(DBAPIError):
        _as_app(pg, a.tenant_id, "DELETE FROM access_notices")


def test_database_rejects_duplicate_incident_source_ref_per_tenant(pg):
    ctx = make_ctx(pg, "dup-src")
    t = pg.for_tenant(ctx)
    t.incidents.create("low", "one", source_ref="same")
    with pytest.raises(DBAPIError, match="ux_incidents_tenant_source_ref"):
        t.incidents.create("low", "two", source_ref="same")
    assert len(t.incidents.list()) == 1


def test_migration_0009_copies_tenant_oidc_settings_into_realms(postgres_url):
    """0009 upgrades from 0008: a tenant with oidc settings gets a realm and role mappings, a duplicate binding is
    skipped, a tenant without settings gets nothing, and the new tables have forced RLS."""
    import json
    from dpe_store.migrate import downgrade, upgrade

    url = make_url(postgres_url)
    name = f"dpe_mig_{uuid.uuid4().hex[:12]}"
    admin = create_engine(url.set(drivername="postgresql+pg8000"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        target = url.set(database=name).render_as_string(hide_password=False)
        upgrade(target, "0008")
        engine = create_engine(url.set(drivername="postgresql+pg8000", database=name))
        settings = {
            "oidc_issuer": "https://Idp.Example.test",
            "oidc_audience": "dpe-api",
            "idp_groups_claim": "grp",
            "idp_group_roles": {"ops": "builder", "admins": "admin", "more-admins": "admin", "x": "bogus"},
        }
        tenants = [
            (str(uuid.uuid4()), "with-oidc", settings),
            (str(uuid.uuid4()), "duplicate", settings),
            (str(uuid.uuid4()), "plain", {}),
        ]
        with engine.begin() as conn:
            for position, (tid, tname, tsettings) in enumerate(tenants):
                conn.execute(
                    text(
                        "INSERT INTO tenants (id, name, status, settings, created_at) VALUES "
                        "(:i, :n, 'active', CAST(:s AS jsonb), now() + (:o || ' seconds')::interval)"
                    ),
                    {"i": tid, "n": tname, "s": json.dumps(tsettings), "o": str(position)},
                )
        upgrade(target, "0009")
        with engine.connect() as conn:
            realms = conn.execute(text("SELECT tenant_id::text, type, name, config FROM auth_realms")).all()
            mappings = conn.execute(
                text("SELECT tenant_id::text, name, roles, rules FROM role_mappings " "ORDER BY name")
            ).all()
            rls = {r[0] for r in conn.execute(text("SELECT relname FROM pg_class WHERE relforcerowsecurity"))}
            heads = conn.execute(text("SELECT version_num FROM alembic_version")).all()
        engine.dispose()
        assert [(r[0], r[1], r[2]) for r in realms] == [(tenants[0][0], "oidc", "oidc-migrated")]
        assert realms[0][3] == {"issuer": "https://Idp.Example.test", "audience": "dpe-api", "groups_claim": "grp"}
        assert [(m[0], m[1], m[2]) for m in mappings] == [
            (tenants[0][0], "oidc-migrated-admin", ["admin"]),
            (tenants[0][0], "oidc-migrated-builder", ["builder"]),
        ]
        assert mappings[0][3] == {"field": {"name": "claims.grp", "any_of": ["admins", "more-admins"]}}
        assert {"auth_realms", "role_mappings", "local_users", "auth_sessions", "auth_signing_keys"} <= rls
        assert [h[0] for h in heads] == ["0009"]
        downgrade(target, "0008")
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def test_migration_0010_binds_local_roles_to_identities_and_copies_late_oidc_settings(postgres_url):
    """0010 upgrades from 0009: a ``local:<username>`` mapping gets the native realm id and user id rule, a mapping
    without a user is left alone, legacy OIDC settings without a realm get one (unless two tenants share the pair),
    ``password_expires_at`` exists, and forced RLS is back on every touched table."""
    import json
    from dpe_store.migrate import downgrade, upgrade

    url = make_url(postgres_url)
    name = f"dpe_mig_{uuid.uuid4().hex[:12]}"
    admin = create_engine(url.set(drivername="postgresql+pg8000"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        target = url.set(database=name).render_as_string(hide_password=False)
        upgrade(target, "0009")
        engine = create_engine(url.set(drivername="postgresql+pg8000", database=name))
        late = {"oidc_issuer": "https://late.example.test", "oidc_audience": "late-aud",
                "idp_group_roles": {"ops": "builder"}}
        shared = {"oidc_issuer": "https://shared.example.test", "oidc_audience": "shared-aud"}
        t_local, t_late, t_twin1, t_twin2 = (str(uuid.uuid4()) for _ in range(4))
        realm_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())
        with engine.begin() as conn:
            for position, (tid, tsettings) in enumerate(
                    [(t_local, {}), (t_late, late), (t_twin1, shared), (t_twin2, shared)]):
                conn.execute(text("INSERT INTO tenants (id, name, status, settings, created_at) VALUES "
                                  "(:i, :n, 'active', CAST(:s AS jsonb), now() + (:o || ' seconds')::interval)"),
                             {"i": tid, "n": f"t{position}", "s": json.dumps(tsettings), "o": str(position)})
        with engine.begin() as conn:
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": t_local})
            conn.execute(text('INSERT INTO auth_realms (id, tenant_id, type, name, config, created_at) '
                              "VALUES (:i, :t, 'native', 'local', '{}'::jsonb, now())"), {"i": realm_id, "t": t_local})
            conn.execute(text("INSERT INTO local_users (id, tenant_id, username, password_hash, created_at) "
                              "VALUES (:i, :t, 'Admin', 'hash-placeholder', now())"), {"i": user_id, "t": t_local})
            for mapping, username in (("local:admin", "admin"), ("local:ghost", "ghost")):
                conn.execute(text("INSERT INTO role_mappings (id, tenant_id, name, roles, rules, created_at) VALUES "
                                  "(gen_random_uuid(), :t, :n, '[\"admin\"]'::jsonb, CAST(:r AS jsonb), now())"),
                             {"t": t_local, "n": mapping,
                              "r": json.dumps({"field": {"name": "username", "equals": username}})})
        upgrade(target, "0010")
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE role_mappings NO FORCE ROW LEVEL SECURITY"))
            conn.execute(text("ALTER TABLE auth_realms NO FORCE ROW LEVEL SECURITY"))
            rules = dict(conn.execute(text("SELECT name, rules FROM role_mappings WHERE tenant_id = :t"),
                                      {"t": t_local}).all())
            realms = conn.execute(text("SELECT tenant_id::text, name, config FROM auth_realms "
                                       "WHERE type = 'oidc'")).all()
            late_maps = conn.execute(text("SELECT name, rules FROM role_mappings WHERE tenant_id = :t"),
                                     {"t": t_late}).all()
            conn.rollback()
            rls = {r[0] for r in conn.execute(text("SELECT relname FROM pg_class WHERE relforcerowsecurity"))}
            column = conn.execute(text("SELECT 1 FROM information_schema.columns WHERE table_name = 'local_users' "
                                       "AND column_name = 'password_expires_at'")).first()
        engine.dispose()
        assert rules["local:admin"] == {"all": [{"field": {"name": "realm_id", "equals": realm_id}},
                                                {"field": {"name": "subject", "equals": user_id}}]}
        assert rules["local:ghost"] == {"field": {"name": "username", "equals": "ghost"}}  # no user: left alone
        assert [(r[0], r[1]) for r in realms] == [(t_late, "oidc-migrated")]
        assert realms[0][2]["issuer"] == "https://late.example.test"
        assert late_maps == [("oidc-migrated-builder", {"field": {"name": "claims.groups", "any_of": ["ops"]}})]
        assert {"tenants", "auth_realms", "role_mappings", "local_users"} <= rls
        assert column is not None
        downgrade(target, "0009")
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
