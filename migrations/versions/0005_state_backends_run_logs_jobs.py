"""Tenant-bound ``state_backends``, ``run_logs`` and ``jobs`` tables for the worker and state backends.

Revision ID: 0005
Revises: 0004

Backward compatible with the previous application version: yes. This only adds tables, and the previous version
does not read or write them.

``downgrade()`` is for tests and local use only. Never run it against a database that holds state backend, run log
or job data.

All three tables carry ``tenant_id`` (NOT NULL), are covered by forced row-level security and are readable and
writable by the tenant in ``app.tenant_id``. ``dpe_app`` grants:

- ``state_backends``: select, insert, update. One backend per environment (unique ``environment_id``).
- ``run_logs``: select and insert only. Log lines are append-only for the application role, with a per-run ``seq``.
- ``jobs``: select, insert, update. The queue claims jobs across tenants as ``dpe_platform``, which has its own
  ``platform_access`` policy and select and update grants on this table only.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TS = sa.TIMESTAMP(timezone=True)
TENANT_ID_SQL = "nullif(current_setting('app.tenant_id', true), '')::uuid"
TABLES = ("state_backends", "run_logs", "jobs")


def _tenant_id() -> sa.Column:
    return sa.Column("tenant_id", UUID(as_uuid=False), sa.ForeignKey("tenants.id"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "state_backends",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        _tenant_id(),
        sa.Column("environment_id", UUID(as_uuid=False), sa.ForeignKey("environments.id"), nullable=False,
                  unique=True),
        sa.Column("account_id", UUID(as_uuid=False), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("strategy", sa.Text, nullable=False),
        sa.Column("config", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("verified_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.CheckConstraint("strategy IN ('tenant_account', 'tfc_workspace', 'platform_managed')",
                           name="ck_state_backends_strategy"),
        sa.CheckConstraint("status IN ('pending', 'active', 'failed')", name="ck_state_backends_status"),
    )
    op.create_table(
        "run_logs",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        _tenant_id(),
        sa.Column("run_id", UUID(as_uuid=False), sa.ForeignKey("deployment_runs.id"), nullable=False),
        sa.Column("seq", sa.Integer, nullable=False),
        sa.Column("level", sa.Text, nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("fields", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", TS, nullable=False),
        sa.CheckConstraint("seq >= 1", name="ck_run_logs_seq"),
        sa.CheckConstraint("level IN ('debug', 'info', 'warning', 'error')", name="ck_run_logs_level"),
        sa.UniqueConstraint("tenant_id", "run_id", "seq", name="uq_run_logs_tenant_run_seq"),
    )
    op.create_table(
        "jobs",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        _tenant_id(),
        sa.Column("run_id", UUID(as_uuid=False), sa.ForeignKey("deployment_runs.id"), nullable=False),
        sa.Column("action", sa.Text, nullable=False),
        sa.Column("account_id", UUID(as_uuid=False), nullable=True),
        sa.Column("status", sa.Text, nullable=False, server_default="queued"),
        sa.Column("worker_id", sa.Text, nullable=True),
        sa.Column("heartbeat_at", TS, nullable=True),
        sa.Column("attempts", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.Integer, nullable=False),
        sa.Column("next_attempt_at", TS, nullable=False),
        sa.Column("cancel_requested", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("last_error", sa.Text, nullable=True),
        sa.Column("requested_by", sa.Text, nullable=False),
        sa.Column("requested_role", sa.Text, nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.CheckConstraint("action IN ('plan', 'apply', 'destroy')", name="ck_jobs_action"),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'interrupted', "
                           "'needs_review')", name="ck_jobs_status"),
    )
    op.create_index("ix_jobs_status_next_attempt_at", "jobs", ["status", "next_attempt_at"])
    for table in TABLES:
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = {TENANT_ID_SQL}) "
                   f"WITH CHECK (tenant_id = {TENANT_ID_SQL})")
    op.execute("GRANT SELECT, INSERT, UPDATE ON state_backends TO dpe_app")
    op.execute("GRANT SELECT, INSERT ON run_logs TO dpe_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON jobs TO dpe_app")
    op.execute("CREATE POLICY platform_access ON jobs TO dpe_platform USING (true) WITH CHECK (true)")
    op.execute("GRANT SELECT, UPDATE ON jobs TO dpe_platform")


def downgrade() -> None:
    op.drop_table("jobs")
    op.drop_table("run_logs")
    op.drop_table("state_backends")
