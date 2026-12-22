"""Incident remediation, notification, DataObs webhook, connector access and platform resource tables.
Revision ID: 0006
Revises: 0005
Backward compatible with the previous application version: yes. This only adds tables and one nullable column
(``incidents.environment_id``). The previous version does not read or write them, and ``SELECT *`` on ``incidents``
still maps because the new field is optional.
``downgrade()`` is for tests and local use only. Never run it against a database that holds this data.
New tables: ``remediations``, ``notification_channels``, ``dataobs_registrations``, ``connector_integrations``,
``access_requests`` (approvals are a JSON list column), ``access_grants``, ``platform_resources`` and
``connector_plugins``. Every table carries ``tenant_id`` (NOT NULL, foreign key, index), has forced row-level
security with the ``tenant_isolation`` policy, and has no DELETE grant except ``notification_channels``.
``connector_plugins`` is insert-only for ``dpe_app``. ``dataobs_registrations`` also has a ``platform_access`` policy
for ``dpe_platform`` (select only), so the webhook can find the tenant from a registration id before any tenant
context exists. Columns that point at environments, runs of another module or external ids carry no foreign key, so
the delete rules of ``EnvironmentRepo`` do not change.
"""
from __future__ import annotations
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID
revision = "0006"
down_revision = "0005"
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


def _json(name: str, default: str | None, nullable: bool = False) -> sa.Column:
    server_default = sa.text(f"'{default}'::jsonb") if default is not None else None
    return sa.Column(name, JSONB, nullable=nullable, server_default=server_default)


def _ts(name: str) -> sa.Column:
    return sa.Column(name, TS, nullable=True)


def _check(column: str, values: tuple[str, ...], name: str) -> sa.CheckConstraint:
    listed = ", ".join(f"'{v}'" for v in values)
    return sa.CheckConstraint(f"{column} IN ({listed})", name=name)


REQUEST_STATES = ("submitted", "policy_checked", "pending_approval", "approved", "rejected", "granting", "active",
                  "failed", "review_due", "expired", "revoked")


GRANT_STATES = ("active", "review_due", "expired", "revoked")
# table -> grants to dpe_app
GRANTS: dict[str, str] = {
    "remediations": "SELECT, INSERT, UPDATE",
    "notification_channels": "SELECT, INSERT, UPDATE, DELETE",
    "dataobs_registrations": "SELECT, INSERT, UPDATE",
    "connector_integrations": "SELECT, INSERT, UPDATE",
    "access_requests": "SELECT, INSERT, UPDATE",
    "access_grants": "SELECT, INSERT, UPDATE",
    "platform_resources": "SELECT, INSERT, UPDATE",
    "connector_plugins": "SELECT, INSERT",
}


def upgrade() -> None:
    op.create_table(
        "remediations", _id(), _tenant_id(), _ref("incident_id", "incidents"), _text("action_id"),
        _text("environment_id"), sa.Column("base_blueprint_version", sa.Integer, nullable=False), _text("summary"),
        _json("blueprint_diff", "{}"), _text("impact", default=""), _text("risk", default="medium"),
        _text("state", default="proposed"), _ref("run_id", "deployment_runs", True),
        _ref("blueprint_id", "blueprints", True), _text("selected_by", nullable=True), _ts("selected_at"),
        _text("outcome", nullable=True), _created_at(),
        sa.CheckConstraint("base_blueprint_version >= 1", name="ck_remediations_version"),
        _check("risk", ("low", "medium", "high"), "ck_remediations_risk"),
        _check("state", ("proposed", "selected"), "ck_remediations_state"),
        sa.CheckConstraint("outcome IS NULL OR outcome IN ('cleared', 'not_cleared')", name="ck_remediations_outcome"),
    )
    op.create_table(
        "notification_channels", _id(), _tenant_id(), _text("kind"), _text("name"), _json("secret_ref", "{}"),
        _json("config", "{}"), _json("events", "[]"), _created_at(),
        _check("kind", ("webhook", "slack", "email", "pagerduty"), "ck_notification_channels_kind"),
    )
    op.create_table(
        "dataobs_registrations", _id(), _tenant_id(), _json("secret_ref", "{}"),
        sa.Column("updated_at", TS, nullable=False), _created_at(), sa.UniqueConstraint("tenant_id"),
    )
    op.create_table(
        "connector_integrations", _id(), _tenant_id(), _text("platform_id"), _json("admin_ref", "{}"),
        _json("config", "{}"), sa.Column("updated_at", TS, nullable=False), _created_at(),
        sa.UniqueConstraint("tenant_id", "platform_id"),
    )
    op.create_table(
        "access_requests", _id(), _tenant_id(), _text("platform_id"), _text("access_mode"), _json("scope", "{}"),
        _text("justification", default=""), _text("duration"), _text("requested_by"), _text("principal", nullable=True),
        _text("state", default="submitted"), _text("reason", nullable=True), _json("policy_results", "[]"),
        _json("plan_preview", None, nullable=True), _json("approvals", "[]"), _ts("decided_at"),
        _text("grant_id", nullable=True), _created_at(),
        _check("access_mode", ("read", "write"), "ck_access_requests_mode"),
        _check("state", REQUEST_STATES, "ck_access_requests_state"),
    )
    op.create_table(
        "access_grants", _id(), _tenant_id(), _ref("request_id", "access_requests"), _text("platform_id"),
        _text("granted_mode"), _json("granted_scope", "{}"), _text("role_name"), _text("principal", nullable=True),
        _json("statements", "[]"), _text("state", default="active"), sa.Column("expires_at", TS, nullable=False),
        _ts("next_review_at"), _ts("review_deadline"), _ts("last_reviewed_at"), _ts("revoked_at"),
        _text("resource_id", nullable=True), _created_at(), sa.UniqueConstraint("request_id"),
        _check("granted_mode", ("read", "write"), "ck_access_grants_mode"),
        _check("state", GRANT_STATES, "ck_access_grants_state"),
    )
    op.create_table(
        "platform_resources", _id(), _tenant_id(), _text("environment_id", nullable=True), _text("component_type"),
        _text("provider_id"), _text("external_id"), _text("name"), _text("managed", default="registered"),
        _text("dataobs_ref", nullable=True), _text("state", default="active"), _ts("retired_at"), _created_at(),
        _check("managed", ("provisioned", "registered"), "ck_platform_resources_managed"),
        _check("state", ("active", "retired"), "ck_platform_resources_state"),
    )
    op.execute("CREATE UNIQUE INDEX ux_platform_resources_active ON platform_resources "
               "(tenant_id, component_type, provider_id, external_id) WHERE state = 'active'")
    op.create_table(
        "connector_plugins", _id(), _tenant_id(), _text("plugin_id"), _text("platform_id"), _text("version"),
        _json("manifest", "{}"), sa.Column("signature_valid", sa.Boolean, nullable=False), _created_at(),
        sa.UniqueConstraint("tenant_id", "plugin_id", "version"),
    )
    op.add_column("incidents", sa.Column("environment_id", sa.Text, nullable=True))
    for table, grants in GRANTS.items():
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = {TENANT_ID_SQL}) "
                   f"WITH CHECK (tenant_id = {TENANT_ID_SQL})")
        op.execute(f"GRANT {grants} ON {table} TO dpe_app")
    op.execute("CREATE POLICY platform_access ON dataobs_registrations FOR SELECT TO dpe_platform USING (true)")
    op.execute("GRANT SELECT ON dataobs_registrations TO dpe_platform")


def downgrade() -> None:
    op.drop_column("incidents", "environment_id")
    for table in ("connector_plugins", "platform_resources", "access_grants", "access_requests",
                  "connector_integrations", "dataobs_registrations", "notification_channels", "remediations"):
        op.drop_table(table)
