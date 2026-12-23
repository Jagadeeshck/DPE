"""Hardening wave 2 store additions: triage records, access notices, webhook audit throttle, revoke request.

Revision ID: 0008
Revises: 0007

Backward compatible with the previous application version: yes. This adds three tables, one nullable column
(``access_grants.revoke_requested_at``) and one partial unique index (``incidents (tenant_id, source_ref)`` where
``source_ref`` is not null). The previous version does not read the new tables or the column. The index makes a
second incident with the same ``source_ref`` of one tenant fail, which the previous version never relied on. If a
database already holds such duplicates, resolve them before upgrading, because ``CREATE UNIQUE INDEX`` fails then.

``downgrade()`` is for tests and local use only. Never run it against a database that holds this data.

New tables: ``triage_records`` (one row per incident of a tenant, reservation state ``reserved`` or ``done``),
``access_notices`` (per-user notices about an access request) and ``webhook_audit_throttle`` (one counter per tenant,
registration and time window). Every table carries ``tenant_id`` (NOT NULL, foreign key, index) and has forced
row-level security with the ``tenant_isolation`` policy. ``triage_records`` and ``webhook_audit_throttle`` also
grant DELETE to ``dpe_app`` (releasing a reservation, pruning old windows). ``access_notices`` has none.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0008"
down_revision = "0007"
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


def _ts(name: str) -> sa.Column:
    return sa.Column(name, TS, nullable=True)


def _check(column: str, values: tuple[str, ...], name: str) -> sa.CheckConstraint:
    listed = ", ".join(f"'{v}'" for v in values)
    return sa.CheckConstraint(f"{column} IN ({listed})", name=name)


# table -> grants to dpe_app
GRANTS: dict[str, str] = {
    "triage_records": "SELECT, INSERT, UPDATE, DELETE",
    "access_notices": "SELECT, INSERT, UPDATE",
    "webhook_audit_throttle": "SELECT, INSERT, UPDATE, DELETE",
}


def upgrade() -> None:
    op.create_table(
        "triage_records", _id(), _tenant_id(), _ref("incident_id", "incidents"), _text("state", default="reserved"),
        _ts("triaged_at"), _json("cause_kinds", "[]"), _text("summary", default=""), _json("actions", "[]"),
        _json("pending_decisions", "[]"), _created_at(), sa.UniqueConstraint("tenant_id", "incident_id"),
        _check("state", ("reserved", "done"), "ck_triage_records_state"),
    )
    op.create_table(
        "access_notices", _id(), _tenant_id(), _text("user_id"), _ref("request_id", "access_requests"), _text("kind"),
        _text("message", default=""), _created_at(), _ts("read_at"),
    )
    op.create_index("ix_access_notices_user", "access_notices", ["tenant_id", "user_id"])
    op.create_table(
        "webhook_audit_throttle", _id(), _tenant_id(), _ref("registration_id", "dataobs_registrations"),
        sa.Column("window_start", TS, nullable=False), sa.Column("count", sa.Integer, nullable=False),
        _created_at(), sa.UniqueConstraint("tenant_id", "registration_id", "window_start"),
        sa.CheckConstraint("count >= 0", name="ck_webhook_audit_throttle_count"),
    )
    op.add_column("access_grants", sa.Column("revoke_requested_at", TS, nullable=True))
    op.execute("CREATE UNIQUE INDEX ux_incidents_tenant_source_ref ON incidents (tenant_id, source_ref) "
               "WHERE source_ref IS NOT NULL")
    for table, grants in GRANTS.items():
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = {TENANT_ID_SQL}) "
                   f"WITH CHECK (tenant_id = {TENANT_ID_SQL})")
        op.execute(f"GRANT {grants} ON {table} TO dpe_app")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ux_incidents_tenant_source_ref")
    op.drop_column("access_grants", "revoke_requested_at")
    for table in ("webhook_audit_throttle", "access_notices", "triage_records"):
        op.drop_table(table)
