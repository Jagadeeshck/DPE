"""SRE persistence: SLO, alert rule and anomaly job desired state with Kibana sync result, schedules, runbooks,
handover reports, alert groups, standing approvals and the Night_Shift shift state.

Revision ID: 0012
Revises: 0011

Backward compatible with the previous application version: yes. This only adds tables. The previous version keeps
these records in process memory and never reads or writes them.

New tables (each with ``tenant_id`` NOT NULL, a foreign key, an index, forced row-level security with the
``tenant_isolation`` policy):
* ``sre_configs``: one row per ``(tenant_id, kind, item_id)`` for ``slo``, ``alert_rule`` and ``anomaly_job``. Holds
  the desired body, the Kibana sync state (``pending``, ``synced``, ``sync_failed``), the failure reason (a code, never
  a response body) and ``pending_delete`` for items removed from the desired list but not yet deleted in Kibana.
* ``sre_records``: JSON documents for ``oncall_schedule``, ``runbook``, ``handover_report`` and ``alert_group``.
* ``standing_approvals``: scope, risk ceiling, expiry, ``max_uses`` and ``uses``. A check constraint keeps
  ``uses <= max_uses``; consuming a use is a conditional UPDATE.
* ``sre_state``: one row per tenant with the Night_Shift shift start and the Alert_Zero counters.

``downgrade()`` is for tests and local use only. Never run it against a database that holds this data.
"""
from __future__ import annotations
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID
revision = "0012"
down_revision = "0011"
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
def _body() -> sa.Column:
    return sa.Column("body", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb"))
def _check(column: str, values: tuple[str, ...], name: str) -> sa.CheckConstraint:
    listed = ", ".join(f"'{v}'" for v in values)
    return sa.CheckConstraint(f"{column} IN ({listed})", name=name)
# table -> grants to dpe_app
GRANTS: dict[str, str] = {
    "sre_configs": "SELECT, INSERT, UPDATE, DELETE",
    "sre_records": "SELECT, INSERT, UPDATE, DELETE",
    "standing_approvals": "SELECT, INSERT, UPDATE, DELETE",
    "sre_state": "SELECT, INSERT, UPDATE",
}
def upgrade() -> None:
    op.create_table(
        "sre_configs", _id(), _tenant_id(), sa.Column("kind", sa.Text, nullable=False),
        sa.Column("item_id", sa.Text, nullable=False), _body(),
        sa.Column("sync_state", sa.Text, nullable=False, server_default="pending"),
        sa.Column("sync_error", sa.Text, nullable=True),
        sa.Column("sync_attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("pending_delete", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("updated_at", TS, nullable=False), sa.Column("synced_at", TS, nullable=True), _created_at(),
        sa.UniqueConstraint("tenant_id", "kind", "item_id"),
        _check("kind", ("slo", "alert_rule", "anomaly_job"), "ck_sre_configs_kind"),
        _check("sync_state", ("pending", "synced", "sync_failed"), "ck_sre_configs_sync_state"),
        sa.CheckConstraint("sync_attempts >= 0", name="ck_sre_configs_attempts"),
    )
    op.create_table(
        "sre_records", _id(), _tenant_id(), sa.Column("kind", sa.Text, nullable=False),
        sa.Column("item_id", sa.Text, nullable=False), _body(), _created_at(),
        sa.UniqueConstraint("tenant_id", "kind", "item_id"),
        _check("kind", ("oncall_schedule", "runbook", "handover_report", "alert_group"), "ck_sre_records_kind"),
    )
    op.create_table(
        "standing_approvals", _id(), _tenant_id(),
        sa.Column("scope", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("risk_ceiling", sa.Text, nullable=False, server_default="low"),
        sa.Column("expires_at", TS, nullable=False), sa.Column("max_uses", sa.Integer, nullable=False),
        sa.Column("uses", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_by", sa.Text, nullable=False, server_default=""), _created_at(),
        _check("risk_ceiling", ("low", "medium", "high"), "ck_standing_approvals_risk"),
        sa.CheckConstraint("max_uses >= 1", name="ck_standing_approvals_max_uses"),
        sa.CheckConstraint("uses >= 0 AND uses <= max_uses", name="ck_standing_approvals_uses"),
    )
    op.create_table(
        "sre_state", _id(), _tenant_id(), sa.Column("shift_start", TS, nullable=True),
        sa.Column("alert_volume", sa.Integer, nullable=False, server_default="0"),
        sa.Column("alert_suppressed", sa.Integer, nullable=False, server_default="0"), _created_at(),
        sa.UniqueConstraint("tenant_id"),
        sa.CheckConstraint("alert_volume >= 0 AND alert_suppressed >= 0", name="ck_sre_state_counters"),
    )
    for table, grants in GRANTS.items():
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = {TENANT_ID_SQL}) "
                   f"WITH CHECK (tenant_id = {TENANT_ID_SQL})")
        op.execute(f"GRANT {grants} ON {table} TO dpe_app")
def downgrade() -> None:
    for table in ("sre_state", "standing_approvals", "sre_records", "sre_configs"):
        op.drop_table(table)
