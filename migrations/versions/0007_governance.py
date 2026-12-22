"""Governance tables: profiles, promotion paths, change requests, review tasks, freezes, integrations, packages,
evidence bundles and drift findings.
Revision ID: 0007
Revises: 0006
Backward compatible with the previous application version: yes. This only adds tables, and the previous version
does not read or write them.
``downgrade()`` is for tests and local use only. Never run it against a database that holds governance data.
Every table carries ``tenant_id`` (NOT NULL), an index on it and forced row-level security. ``dpe_app`` gets no
DELETE grant anywhere. ``freezes``, ``evidence_bundles`` and ``drift_findings`` are insert-only. A trigger rejects
any update of a ``change_requests`` row whose state is already applied, failed or cancelled.
"""

from __future__ import annotations
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID
revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None
TS = sa.TIMESTAMP(timezone=True)
TENANT_ID_SQL = "nullif(current_setting('app.tenant_id', true), '')::uuid"
# table -> grants to dpe_app
GRANTS: dict[str, str] = {
    "governance_profiles": "SELECT, INSERT, UPDATE",
    "promotion_paths": "SELECT, INSERT, UPDATE",
    "change_requests": "SELECT, INSERT, UPDATE",
    "review_tasks": "SELECT, INSERT, UPDATE",
    "freezes": "SELECT, INSERT",
    "integrations": "SELECT, INSERT, UPDATE",
    "implementation_packages": "SELECT, INSERT, UPDATE",
    "evidence_bundles": "SELECT, INSERT",
    "drift_findings": "SELECT, INSERT",
}


def _id() -> sa.Column:
    return sa.Column("id", UUID(as_uuid=False), primary_key=True)


def _tenant_id() -> sa.Column:
    return sa.Column("tenant_id", UUID(as_uuid=False), sa.ForeignKey("tenants.id"), nullable=False)


def _created_at() -> sa.Column:
    return sa.Column("created_at", TS, nullable=False)


def _updated_at() -> sa.Column:
    return sa.Column("updated_at", TS, nullable=False)


def _ref(name: str, target: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, UUID(as_uuid=False), sa.ForeignKey(f"{target}.id"), nullable=nullable)


def _text(name: str, nullable: bool = False, default: str | None = None) -> sa.Column:
    return sa.Column(name, sa.Text, nullable=nullable, server_default=default)


def _json(name: str, default: str) -> sa.Column:
    return sa.Column(name, JSONB, nullable=False, server_default=sa.text(f"'{default}'::jsonb"))


def _bool(name: str, default: bool) -> sa.Column:
    return sa.Column(name, sa.Boolean, nullable=False, server_default=sa.text("true" if default else "false"))


def upgrade() -> None:
    op.create_table(
        "governance_profiles",
        _id(),
        _tenant_id(),
        _ref("environment_id", "environments", True),
        sa.Column("required_approvals", sa.Integer, nullable=False, server_default="0"),
        _json("allowed_windows", "[]"),
        _bool("freeze_active", False),
        _bool("require_ticket", False),
        _text("ticket_system", True),
        _bool("allow_standing_approvals", False),
        _text("drift_schedule", True),
        _bool("require_predecessor_applied", True),
        _bool("allow_external_write", False),
        _created_at(),
        _updated_at(),
        sa.UniqueConstraint("tenant_id", "environment_id"),
        sa.CheckConstraint("required_approvals >= 0", name="ck_governance_profiles_approvals"),
    )
    # NULLs are distinct in the unique constraint above, so the tenant default needs its own partial index.
    op.create_index(
        "uq_governance_profiles_tenant_default",
        "governance_profiles",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("environment_id IS NULL"),
    )
    op.create_table(
        "promotion_paths",
        _id(),
        _tenant_id(),
        _ref("project_id", "projects"),
        _json("ordered_environment_ids", "[]"),
        _created_at(),
        _updated_at(),
        sa.UniqueConstraint("tenant_id", "project_id"),
    )
    op.create_table(
        "change_requests",
        _id(),
        _tenant_id(),
        _ref("environment_id", "environments"),
        _ref("project_id", "projects"),
        _text("kind", default="standard"),
        sa.Column("blueprint_version", sa.Integer, nullable=False),
        _ref("plan_run_id", "deployment_runs"),
        _ref("apply_run_id", "deployment_runs", True),
        _text("ticket_ref", True),
        _text("state", default="open"),
        _text("reason", True),
        _text("break_glass_approved_by", True),
        _text("requested_by"),
        _json("details", "{}"),
        _text("evidence_ref", True),
        _text("evidence_checksum", True),
        _created_at(),
        _updated_at(),
        sa.CheckConstraint("kind IN ('standard', 'break_glass')", name="ck_change_requests_kind"),
        sa.CheckConstraint("state IN ('open', 'applied', 'failed', 'cancelled')", name="ck_change_requests_state"),
    )
    op.create_table(
        "review_tasks",
        _id(),
        _tenant_id(),
        _ref("change_request_id", "change_requests"),
        _text("assignee", True),
        _text("state", default="open"),
        _text("ticket_ref", True),
        _created_at(),
        sa.CheckConstraint("state IN ('open', 'done', 'overdue')", name="ck_review_tasks_state"),
    )
    op.create_table(
        "freezes",
        _id(),
        _tenant_id(),
        _json("environment_ids", "[]"),
        sa.Column("start", TS, nullable=False),
        sa.Column("end", TS, nullable=False),
        _text("reason"),
        _created_at(),
    )
    op.create_table(
        "integrations",
        _id(),
        _tenant_id(),
        _text("kind"),
        _json("config", "{}"),
        _json("secret_ref", "{}"),
        _created_at(),
        _updated_at(),
        sa.UniqueConstraint("tenant_id", "kind"),
    )
    op.create_table(
        "implementation_packages",
        _id(),
        _tenant_id(),
        _ref("change_request_id", "change_requests"),
        sa.Column("version", sa.Integer, nullable=False),
        _json("content", "{}"),
        _text("checksum"),
        _text("ticket_ref", True),
        _created_at(),
        sa.UniqueConstraint("change_request_id", "version"),
        sa.CheckConstraint("version >= 1", name="ck_implementation_packages_version"),
    )
    op.create_table(
        "evidence_bundles",
        _id(),
        _tenant_id(),
        _ref("change_request_id", "change_requests"),
        _json("content", "{}"),
        _text("checksum"),
        _created_at(),
        sa.UniqueConstraint("change_request_id"),
    )
    op.create_table(
        "drift_findings",
        _id(),
        _tenant_id(),
        _ref("environment_id", "environments"),
        _ref("run_id", "deployment_runs", True),
        _json("summary", "{}"),
        sa.Column("detected_at", TS, nullable=False),
        _ref("incident_id", "incidents", True),
        _created_at(),
    )
    for table, grants in GRANTS.items():
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = {TENANT_ID_SQL}) "
            f"WITH CHECK (tenant_id = {TENANT_ID_SQL})"
        )
        op.execute(f"GRANT {grants} ON {table} TO dpe_app")
    # Defense in depth: terminal change requests cannot change even for a role that holds UPDATE.
    op.execute(
        """CREATE FUNCTION deny_terminal_change_request_update() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.state IN ('applied', 'failed', 'cancelled') THEN
                RAISE EXCEPTION 'terminal change requests are immutable'
                    USING ERRCODE = 'integrity_constraint_violation';
            END IF;
            RETURN NEW;
        END $$"""
    )
    op.execute(
        "CREATE TRIGGER change_requests_terminal BEFORE UPDATE ON change_requests "
        "FOR EACH ROW EXECUTE FUNCTION deny_terminal_change_request_update()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS change_requests_terminal ON change_requests")
    op.execute("DROP FUNCTION IF EXISTS deny_terminal_change_request_update()")
    for table in (
        "drift_findings",
        "evidence_bundles",
        "implementation_packages",
        "integrations",
        "freezes",
        "review_tasks",
        "change_requests",
        "promotion_paths",
        "governance_profiles",
    ):
        op.drop_table(table)
