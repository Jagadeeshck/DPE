"""Initial schema: tenants, tenant-owned tables, row-level security, roles and grants.

Revision ID: 0001
Revises:
Backward compatible with the previous application version: yes (first schema, nothing to be compatible with).

Roles (created NOLOGIN; deployments grant them to the login role the application uses):
- ``dpe_app``: tenant-scoped access. Subject to RLS. INSERT and SELECT only on ``audit_events`` and ``blueprints``.
- ``dpe_platform``: platform administration (tenants, users, memberships).
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TS = sa.TIMESTAMP(timezone=True)
TENANT_ID_SQL = "nullif(current_setting('app.tenant_id', true), '')::uuid"


def _id() -> sa.Column:
    return sa.Column("id", UUID(as_uuid=False), primary_key=True)


def _tenant_id() -> sa.Column:
    return sa.Column("tenant_id", UUID(as_uuid=False), sa.ForeignKey("tenants.id"), nullable=False)


def _created_at() -> sa.Column:
    return sa.Column("created_at", TS, nullable=False)


def _ref(name: str, target: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, UUID(as_uuid=False), sa.ForeignKey(f"{target}.id"), nullable=nullable)


def _text(name: str, nullable: bool = False, default: str | None = None) -> sa.Column:
    return sa.Column(name, sa.Text, nullable=nullable, server_default=default)


def _json(name: str, default: str) -> sa.Column:
    return sa.Column(name, JSONB, nullable=False, server_default=sa.text(f"'{default}'::jsonb"))


# table -> (grants to dpe_app)
TENANT_TABLES: dict[str, str] = {
    "memberships": "",
    "workspaces": "SELECT, INSERT",
    "projects": "SELECT, INSERT, UPDATE, DELETE",
    "accounts": "SELECT, INSERT, UPDATE",
    "environments": "SELECT, INSERT, UPDATE",
    "blueprints": "SELECT, INSERT",
    "incidents": "SELECT, INSERT, UPDATE",
    "deployment_runs": "SELECT, INSERT, UPDATE",
    "approvals": "SELECT, INSERT, UPDATE",
    "connections": "SELECT, INSERT, UPDATE",
    "usage_records": "SELECT, INSERT",
    "quotas": "SELECT, INSERT, UPDATE",
    "audit_events": "SELECT, INSERT",
}


def upgrade() -> None:
    op.execute("""DO $$ BEGIN
        IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dpe_app') THEN CREATE ROLE dpe_app NOLOGIN; END IF;
        IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dpe_platform') THEN
            CREATE ROLE dpe_platform NOLOGIN;
        END IF;
    END $$""")

    op.create_table("tenants", _id(), _text("name"), _text("status", default="active"), _json("settings", "{}"),
                    _created_at(), sa.CheckConstraint("status IN ('active', 'suspended')", name="ck_tenants_status"))
    op.create_table("users", _id(), _text("email"), _text("display_name", default=""),
                    _text("idp_subject", nullable=True), _created_at(), sa.UniqueConstraint("email"))
    op.create_table("memberships", _id(), _tenant_id(), _ref("user_id", "users"), _text("role"), _created_at(),
                    sa.UniqueConstraint("tenant_id", "user_id"))
    op.create_table("workspaces", _id(), _tenant_id(), _text("name"), _text("description", default=""),
                    _text("owner", nullable=True), _created_at())
    op.create_table("projects", _id(), _tenant_id(), _ref("workspace_id", "workspaces", True), _text("name"),
                    _text("description", default=""), _text("provider_id", nullable=True), _json("labels", "{}"),
                    _created_at(), sa.Column("updated_at", TS, nullable=False))
    op.create_table("connections", _id(), _tenant_id(), _text("provider_id"), _text("name"),
                    _json("secret_ref", "{}"), _json("metadata", "{}"), _text("status", default="pending"),
                    sa.Column("verified_at", TS, nullable=True), _created_at())
    op.create_table("accounts", _id(), _tenant_id(), _text("provider_id"), _text("external_id"),
                    _ref("connection_id", "connections"), _text("status", default="pending"),
                    sa.Column("verified_at", TS, nullable=True), _created_at())
    op.create_table("environments", _id(), _tenant_id(), _ref("project_id", "projects"), _text("name"),
                    _text("type", default="development"), _text("region", nullable=True),
                    _ref("account_id", "accounts", True), _text("policy_profile", nullable=True), _created_at(),
                    sa.UniqueConstraint("project_id", "name"))
    op.create_table("blueprints", _id(), _tenant_id(), _ref("project_id", "projects"),
                    _ref("environment_id", "environments"), sa.Column("version", sa.Integer, nullable=False),
                    sa.Column("components", JSONB, nullable=False), _json("constraints", "{}"),
                    _text("created_by"), _created_at(), sa.UniqueConstraint("environment_id", "version"),
                    sa.CheckConstraint("version >= 1", name="ck_blueprints_version"))
    op.create_table("incidents", _id(), _tenant_id(), _text("resource_id", nullable=True), _text("severity"),
                    _text("title"), _text("state", default="open"), _text("source_ref", nullable=True),
                    sa.Column("cleared_at", TS, nullable=True), _created_at())
    op.create_table("deployment_runs", _id(), _tenant_id(), _ref("project_id", "projects"),
                    _ref("environment_id", "environments"), _ref("blueprint_id", "blueprints"),
                    sa.Column("blueprint_version", sa.Integer, nullable=False), _text("action"),
                    _text("status", default="queued"), _ref("plan_run_id", "deployment_runs", True),
                    _ref("incident_id", "incidents", True),
                    sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
                    _text("requested_by"), _json("outputs", "{}"), _text("error", nullable=True), _created_at(),
                    sa.Column("updated_at", TS, nullable=False))
    op.create_table("approvals", _id(), _tenant_id(), _ref("run_id", "deployment_runs"), _text("type"),
                    _text("decision", default="pending"), _text("approver", nullable=True),
                    _text("comment", default=""), sa.Column("decided_at", TS, nullable=True), _created_at())
    op.create_table("usage_records", _id(), _tenant_id(), _text("kind"),
                    sa.Column("quantity", sa.Float, nullable=False), _text("resource_id", nullable=True),
                    _created_at(), sa.CheckConstraint("quantity >= 0", name="ck_usage_quantity"))
    op.create_table("quotas", _id(), _tenant_id(), _text("name"), sa.Column("limit", sa.Integer, nullable=False),
                    _created_at(), sa.UniqueConstraint("tenant_id", "name"),
                    sa.CheckConstraint('"limit" >= 0', name="ck_quotas_limit"))
    op.create_table("audit_events", _id(), _tenant_id(), sa.Column("seq", sa.Integer, nullable=False),
                    _created_at(), _text("actor_type"), _text("actor_id"), _text("action"), _text("resource_type"),
                    _text("resource_id"), _json("metadata", "{}"), _text("prev_hash"), _text("hash"),
                    sa.UniqueConstraint("tenant_id", "seq"), sa.CheckConstraint("seq >= 1", name="ck_audit_seq"))

    for table, grants in TENANT_TABLES.items():
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = {TENANT_ID_SQL}) "
                   f"WITH CHECK (tenant_id = {TENANT_ID_SQL})")
        if grants:
            op.execute(f"GRANT {grants} ON {table} TO dpe_app")

    # Platform administration. Memberships stay under RLS for dpe_app (which gets no grant); dpe_platform sees all.
    op.execute("CREATE POLICY platform_access ON memberships TO dpe_platform USING (true) WITH CHECK (true)")
    op.execute("GRANT SELECT, INSERT, UPDATE ON tenants, users, memberships TO dpe_platform")
    # Tenant-scoped code only needs to know whether its own tenant is suspended.
    op.execute("GRANT SELECT (id, status) ON tenants TO dpe_app")

    # Defense in depth: terminal runs cannot change even for a role that holds UPDATE.
    op.execute("""CREATE FUNCTION deny_terminal_run_update() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.status IN ('succeeded', 'failed', 'cancelled') THEN
                RAISE EXCEPTION 'terminal runs are immutable' USING ERRCODE = 'integrity_constraint_violation';
            END IF;
            RETURN NEW;
        END $$""")
    op.execute("CREATE TRIGGER deployment_runs_terminal BEFORE UPDATE ON deployment_runs "
               "FOR EACH ROW EXECUTE FUNCTION deny_terminal_run_update()")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS deployment_runs_terminal ON deployment_runs")
    op.execute("DROP FUNCTION IF EXISTS deny_terminal_run_update()")
    for table in ("audit_events", "quotas", "usage_records", "approvals", "deployment_runs", "incidents",
                  "blueprints", "environments", "accounts", "connections", "projects", "workspaces",
                  "memberships", "users", "tenants"):
        op.drop_table(table)
