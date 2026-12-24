"""Authentication realms hardening: identity-bound local roles, one-time password expiry, legacy OIDC settings.

Revision ID: 0010
Revises: 0009

Backward compatible with the previous application version: yes for the schema (one nullable column). The data
steps change what the previous version would grant: it reads ``local:<username>`` mappings with a username rule, and
after this migration those rules name the native realm id and the user id instead. The previous version does not
know the ``realm_id`` and ``subject`` facts, so local users of a tenant lose their role there until it is upgraded.
Roll the application forward together with this migration.

1. ``local_users.password_expires_at`` (nullable): when a one-time password stops working. Existing rows stay NULL.
2. Every role mapping named ``local:<username>`` whose user exists is rewritten to
   ``{"all": [realm_id equals <native realm id>, subject equals <user id>]}`` with the tenant's native realm (the first
   enabled native realm in chain order, else the first native realm). A mapping without a matching user or native
   realm is left as is; its username-only rule is ignored by the application, which requires a realm condition.
3. Tenant settings ``oidc_issuer`` and ``oidc_audience`` that still have no realm record (tenants created after
   0009) are copied into an ``oidc-migrated`` realm with one ``oidc-migrated-<role>`` mapping per role, as in 0009.
   A pair already bound by any realm, or named by the settings of more than one tenant, is skipped.

The data steps write no audit events (the migration is not an actor of any tenant chain). Forced row-level security
is lifted on the touched tables for the duration of the transaction and restored before it ends. ``downgrade()`` drops
the column only and is for tests and local use.
"""

from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

ROLES = ("viewer", "builder", "approver", "admin")
TABLES = ("tenants", "auth_realms", "role_mappings", "local_users")


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def upgrade() -> None:
    op.add_column("local_users", sa.Column("password_expires_at", sa.TIMESTAMP(timezone=True), nullable=True))
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    _bind_local_mappings()
    _migrate_remaining_oidc_settings()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _bind_local_mappings() -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, tenant_id, name FROM role_mappings WHERE name LIKE 'local:%'")).all()
    for mapping_id, tenant_id, name in rows:
        username = name[len("local:"):]
        user = bind.execute(
            sa.text("SELECT id FROM local_users WHERE tenant_id = :t AND lower(username) = lower(:u)"),
            {"t": tenant_id, "u": username},
        ).first()
        realm = bind.execute(
            sa.text(
                "SELECT id FROM auth_realms WHERE tenant_id = :t AND type = 'native' "
                'ORDER BY enabled DESC, "order", created_at, id LIMIT 1'
            ),
            {"t": tenant_id},
        ).first()
        if user is None or realm is None:
            continue
        rules = {"all": [{"field": {"name": "realm_id", "equals": str(realm[0])}},
                         {"field": {"name": "subject", "equals": str(user[0])}}]}
        bind.execute(
            sa.text("UPDATE role_mappings SET rules = CAST(:r AS jsonb), updated_at = now() WHERE id = :id"),
            {"r": json.dumps(rules), "id": mapping_id},
        )


def _migrate_remaining_oidc_settings() -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, settings FROM tenants ORDER BY created_at, id")).all()
    pairs: dict[tuple[str, str], int] = {}
    for _, raw in rows:
        settings = _as_dict(raw)
        issuer, audience = settings.get("oidc_issuer"), settings.get("oidc_audience")
        if isinstance(issuer, str) and issuer and isinstance(audience, str) and audience:
            pairs[(issuer.lower(), audience)] = pairs.get((issuer.lower(), audience), 0) + 1
    for tenant_id, raw in rows:
        settings = _as_dict(raw)
        issuer, audience = settings.get("oidc_issuer"), settings.get("oidc_audience")
        if not (isinstance(issuer, str) and issuer and isinstance(audience, str) and audience):
            continue
        if pairs[(issuer.lower(), audience)] > 1:
            continue  # two tenants claim the pair: neither gets it
        taken = bind.execute(
            sa.text(
                "SELECT 1 FROM auth_realms WHERE type IN ('oidc', 'jwt') AND lower(config->>'issuer') = lower(:i) "
                "AND config->>'audience' = :a"
            ),
            {"i": issuer, "a": audience},
        ).first()
        name_taken = bind.execute(
            sa.text("SELECT 1 FROM auth_realms WHERE tenant_id = :t AND lower(name) = 'oidc-migrated'"),
            {"t": str(tenant_id)},
        ).first()
        if taken is not None or name_taken is not None:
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
            exists = bind.execute(
                sa.text("SELECT 1 FROM role_mappings WHERE tenant_id = :t AND lower(name) = :n"),
                {"t": str(tenant_id), "n": f"oidc-migrated-{role}"},
            ).first()
            if exists is not None:
                continue
            rules = {"field": {"name": f"claims.{claim}", "any_of": groups}}
            bind.execute(
                sa.text(
                    "INSERT INTO role_mappings (id, tenant_id, name, enabled, roles, rules, created_at) "
                    "VALUES (gen_random_uuid(), :t, :n, true, CAST(:r AS jsonb), CAST(:u AS jsonb), now())"
                ),
                {"t": str(tenant_id), "n": f"oidc-migrated-{role}", "r": json.dumps([role]), "u": json.dumps(rules)},
            )


def downgrade() -> None:
    op.drop_column("local_users", "password_expires_at")
