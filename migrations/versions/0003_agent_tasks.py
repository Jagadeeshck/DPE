"""Tenant-bound ``agent_tasks`` table for the agent layer.

Revision ID: 0003
Revises: 0002
Backward compatible with the previous application version: yes. This only adds a table, and the previous version
does not read or write it.
``downgrade()`` is for tests and local use only. Never run it against a database that holds agent task data.

Agent calls were stored in process memory before. ``input`` and ``output`` hold redacted data only. Rows carry
``tenant_id`` (NOT NULL), are covered by forced row-level security and are readable and writable only by the tenant
in ``app.tenant_id``. ``dpe_app`` may select, insert and update. There is no delete grant.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

TS = sa.TIMESTAMP(timezone=True)
TENANT_ID_SQL = "nullif(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.create_table(
        "agent_tasks",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        sa.Column("tenant_id", UUID(as_uuid=False), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("agent_type", sa.Text, nullable=False),
        sa.Column("input", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("output", JSONB, nullable=True),
        sa.Column("fallback", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("completed_at", TS, nullable=True),
        sa.CheckConstraint("status IN ('pending', 'succeeded', 'failed')", name="ck_agent_tasks_status"),
    )
    op.create_index("ix_agent_tasks_tenant_id", "agent_tasks", ["tenant_id"])
    op.execute("ALTER TABLE agent_tasks ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE agent_tasks FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON agent_tasks USING (tenant_id = {TENANT_ID_SQL}) "
               f"WITH CHECK (tenant_id = {TENANT_ID_SQL})")
    op.execute("GRANT SELECT, INSERT, UPDATE ON agent_tasks TO dpe_app")


def downgrade() -> None:
    op.drop_table("agent_tasks")
