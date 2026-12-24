"""Authentication realms: realms, role mappings, local users, refresh-token families and signing keys.

Revision ID: 0009
Revises: 0008

Backward compatible with the previous application version: yes. This adds five tables and no change to existing
ones. The previous version does not read them and keeps authenticating through the tenant settings
``oidc_issuer``, ``oidc_audience`` and ``idp_group_roles``, which this migration leaves in place. A data step copies
those settings into an ``oidc`` realm named ``oidc-migrated`` and one role mapping per role (``oidc-migrated-<role>``)
for every tenant that has an issuer and an audience. A tenant whose (issuer, audience) pair is already bound is
skipped, because the pair is unique across all tenants. The data step writes no audit events (the migration is not an
actor of any tenant chain). ``downgrade()`` is for tests and local use only. Never run it against a database that
holds this data.

Tables: ``auth_realms`` (``tenant_id`` is NULL for a platform realm), ``role_mappings``, ``local_users``,
``auth_sessions`` (refresh-token families, hashes only) and ``auth_signing_keys`` (platform level, no ``tenant_id``).
Every table with a ``tenant_id`` has an index on it, forced row-level security and the ``tenant_isolation`` policy.
``dpe_app`` cannot see a platform realm (its ``tenant_id`` is NULL, which never equals the session tenant).
``dpe_platform`` gets the ``platform_access`` policy and reads, inserts and updates ``auth_realms``, which is how the
platform repository finds the realm that owns an (issuer, audience) pair. ``auth_signing_keys`` is reachable only by
``dpe_platform``. ``dpe_app`` grants: ``auth_realms`` and ``role_mappings`` SELECT, INSERT, UPDATE, DELETE;
``local_users`` and ``auth_sessions`` SELECT, INSERT, UPDATE (no DELETE).

Unique keys: realm name per tenant (case-insensitive) and per platform, ``(lower(issuer), audience)`` across every
oidc and jwt realm, role mapping name per tenant, username per tenant (case-insensitive), token family id and signing
``kid``.
"""

from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

TS = sa.TIMESTAMP(timezone=True)
TENANT_ID_SQL = "nullif(current_setting('app.tenant_id', true), '')::uuid"
ROLES = ("viewer", "builder", "approver", "admin")


def _id() -> sa.Column:
    return sa.Column("id", UUID(as_uuid=False), primary_key=True)


def _tenant_id(nullable: bool = False) -> sa.Column:
    return sa.Column("tenant_id", UUID(as_uuid=False), sa.ForeignKey("tenants.id"), nullable=nullable)


def _created_at() -> sa.Column:
    return sa.Column("created_at", TS, nullable=False)


def _updated_at() -> sa.Column:
    return sa.Column("updated_at", TS, nullable=True)


def _text(name: str, nullable: bool = False, default: str | None = None) -> sa.Column:
    return sa.Column(name, sa.Text, nullable=nullable, server_default=default)


def _json(name: str, default: str) -> sa.Column:
    return sa.Column(name, JSONB, nullable=False, server_default=sa.text(f"'{default}'::jsonb"))


def _check(column: str, values: tuple[str, ...], name: str) -> sa.CheckConstraint:
    listed = ", ".join(f"'{v}'" for v in values)
    return sa.CheckConstraint(f"{column} IN ({listed})", name=name)


# table -> grants to dpe_app (auth_signing_keys is platform only)
GRANTS: dict[str, str] = {
    "auth_realms": "SELECT, INSERT, UPDATE, DELETE",
    "role_mappings": "SELECT, INSERT, UPDATE, DELETE",
    "local_users": "SELECT, INSERT, UPDATE",
    "auth_sessions": "SELECT, INSERT, UPDATE",
}


def upgrade() -> None:
    op.create_table(
        "auth_realms",
        _id(),
        _tenant_id(nullable=True),
        _text("type"),
        _text("name"),
        sa.Column("order", sa.Integer, nullable=False, server_default="0"),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        _json("config", "{}"),
        _created_at(),
        _updated_at(),
        _check("type", ("native", "oidc", "jwt"), "ck_auth_realms_type"),
        sa.CheckConstraint('"order" >= 0', name="ck_auth_realms_order"),
    )
    op.create_table(
        "role_mappings",
        _id(),
        _tenant_id(),
        _text("name"),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        _json("roles", "[]"),
        _json("rules", "{}"),
        _created_at(),
        _updated_at(),
    )
    op.create_table(
        "local_users",
        _id(),
        _tenant_id(),
        _text("username"),
        _text("email", default=""),
        _text("password_hash"),
        _json("mfa", "{}"),
        _text("status", default="active"),
        sa.Column("failed_attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("locked_until", TS, nullable=True),
        sa.Column("must_change_password", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("last_login_at", TS, nullable=True),
        _created_at(),
        _updated_at(),
        _check("status", ("active", "disabled"), "ck_local_users_status"),
        sa.CheckConstraint("failed_attempts >= 0", name="ck_local_users_failed_attempts"),
    )
    op.create_table(
        "auth_sessions",
        _id(),
        _tenant_id(),
        _text("family_id"),
        _text("user_id"),
        _text("realm_id"),
        _text("current_token_hash"),
        _json("previous_hashes", "[]"),
        _text("status", default="active"),
        sa.Column("expires_at", TS, nullable=False),
        _text("revoked_reason", nullable=True),
        _created_at(),
        _updated_at(),
        _check("status", ("active", "revoked"), "ck_auth_sessions_status"),
    )
    op.create_table(
        "auth_signing_keys",
        _id(),
        _text("kid"),
        _json("secret_ref", "{}"),
        _text("status", default="active"),
        sa.Column("not_before", TS, nullable=False),
        sa.Column("retire_after", TS, nullable=True),
        _created_at(),
        _check("status", ("active", "retiring", "retired"), "ck_auth_signing_keys_status"),
        sa.UniqueConstraint("kid", name="ux_auth_signing_keys_kid"),
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_auth_realms_tenant_name ON auth_realms (tenant_id, lower(name)) "
        "WHERE tenant_id IS NOT NULL"
    )
    op.execute("CREATE UNIQUE INDEX ux_auth_realms_platform_name ON auth_realms (lower(name)) WHERE tenant_id IS NULL")
    op.execute(
        "CREATE UNIQUE INDEX ux_auth_realms_binding ON auth_realms "
        "(lower(config->>'issuer'), (config->>'audience')) WHERE type IN ('oidc', 'jwt') "
        "AND config->>'issuer' IS NOT NULL AND config->>'audience' IS NOT NULL"
    )
    op.execute("CREATE UNIQUE INDEX ux_role_mappings_tenant_name ON role_mappings (tenant_id, lower(name))")
    op.execute("CREATE UNIQUE INDEX ux_local_users_tenant_username ON local_users (tenant_id, lower(username))")
    op.create_index("ux_auth_sessions_family", "auth_sessions", ["family_id"], unique=True)
    op.create_index("ix_auth_sessions_user", "auth_sessions", ["tenant_id", "user_id"])
    op.create_index("ix_auth_sessions_token", "auth_sessions", ["tenant_id", "current_token_hash"])

    _migrate_tenant_oidc_settings()

    for table, grants in GRANTS.items():
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = {TENANT_ID_SQL}) "
            f"WITH CHECK (tenant_id = {TENANT_ID_SQL})"
        )
        op.execute(f"GRANT {grants} ON {table} TO dpe_app")
    op.execute("CREATE POLICY platform_access ON auth_realms TO dpe_platform USING (true) WITH CHECK (true)")
    op.execute("GRANT SELECT, INSERT, UPDATE ON auth_realms TO dpe_platform")
    op.execute("ALTER TABLE auth_signing_keys ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE auth_signing_keys FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY platform_access ON auth_signing_keys TO dpe_platform USING (true) WITH CHECK (true)")
    op.execute("GRANT SELECT, INSERT, UPDATE ON auth_signing_keys TO dpe_platform")


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _migrate_tenant_oidc_settings() -> None:
    """Copy ``oidc_issuer``, ``oidc_audience``, ``idp_groups_claim`` and ``idp_group_roles`` into realm records.
    Runs before row-level security is enabled on the new tables. The owner is subject to the forced policies on
    ``tenants``, so they are lifted for the duration of the read (the migration is one transaction)."""
    bind = op.get_bind()
    op.execute("ALTER TABLE tenants NO FORCE ROW LEVEL SECURITY")
    rows = bind.execute(sa.text("SELECT id, settings FROM tenants ORDER BY created_at, id")).all()
    op.execute("ALTER TABLE tenants FORCE ROW LEVEL SECURITY")
    for tenant_id, raw in rows:
        settings = _as_dict(raw)
        issuer, audience = settings.get("oidc_issuer"), settings.get("oidc_audience")
        if not (isinstance(issuer, str) and issuer and isinstance(audience, str) and audience):
            continue
        taken = bind.execute(
            sa.text(
                "SELECT 1 FROM auth_realms WHERE type IN ('oidc', 'jwt') AND lower(config->>'issuer') = lower(:i) "
                "AND config->>'audience' = :a"
            ),
            {"i": issuer, "a": audience},
        ).first()
        if taken is not None:
            continue
        claim = settings.get("idp_groups_claim") or "groups"
        config = {"issuer": issuer, "audience": audience, "groups_claim": claim}
        bind.execute(
            sa.text(
                'INSERT INTO auth_realms (id, tenant_id, type, name, "order", enabled, config, created_at) '
                "VALUES (gen_random_uuid(), :t, 'oidc', 'oidc-migrated', 0, true, CAST(:c AS jsonb), now())"
            ),
            {"t": str(tenant_id), "c": json.dumps(config)},
        )
        by_role: dict[str, list[str]] = {}
        for group, role in sorted(_as_dict(settings.get("idp_group_roles")).items()):
            if isinstance(role, str) and role in ROLES:
                by_role.setdefault(role, []).append(group)
        for role, groups in by_role.items():
            rules = {"field": {"name": f"claims.{claim}", "any_of": groups}}
            bind.execute(
                sa.text(
                    "INSERT INTO role_mappings (id, tenant_id, name, enabled, roles, rules, created_at) "
                    "VALUES (gen_random_uuid(), :t, :n, true, CAST(:r AS jsonb), CAST(:u AS jsonb), now())"
                ),
                {"t": str(tenant_id), "n": f"oidc-migrated-{role}", "r": json.dumps([role]), "u": json.dumps(rules)},
            )


def downgrade() -> None:
    for table in ("auth_signing_keys", "auth_sessions", "local_users", "role_mappings", "auth_realms"):
        op.drop_table(table)
