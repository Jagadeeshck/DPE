"""Row-level security on ``tenants`` and database-level append-only guard for ``audit_events``.

Revision ID: 0002
Revises: 0001

Backward compatible with the previous application version: yes. ``dpe_app`` still reads its own ``tenants`` row
(``id`` and ``status``), ``dpe_platform`` keeps full access, and the application never updates or deletes audit rows.

``downgrade()`` is for tests and local use only. Never run it against a database that holds audit data.

- ``tenants``: RLS is enabled and forced. ``dpe_app`` sees only the row of the tenant in ``app.tenant_id``.
  ``dpe_platform`` sees and changes every row.
- ``audit_events``: triggers reject UPDATE, DELETE and TRUNCATE for every role, including the table owner and
  superusers. Without them the owner could rewrite history because the grants only restrict ``dpe_app``.
"""
from __future__ import annotations

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TENANT_ID_SQL = "nullif(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tenants FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_self ON tenants FOR SELECT TO dpe_app USING (id = {TENANT_ID_SQL})")
    op.execute("CREATE POLICY platform_access ON tenants TO dpe_platform USING (true) WITH CHECK (true)")
    op.execute("""CREATE FUNCTION deny_audit_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit events are append-only' USING ERRCODE = 'integrity_constraint_violation';
        END $$""")
    op.execute("CREATE TRIGGER audit_events_append_only BEFORE UPDATE OR DELETE ON audit_events "
               "FOR EACH ROW EXECUTE FUNCTION deny_audit_change()")
    op.execute("CREATE TRIGGER audit_events_no_truncate BEFORE TRUNCATE ON audit_events "
               "FOR EACH STATEMENT EXECUTE FUNCTION deny_audit_change()")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_events_no_truncate ON audit_events")
    op.execute("DROP TRIGGER IF EXISTS audit_events_append_only ON audit_events")
    op.execute("DROP FUNCTION IF EXISTS deny_audit_change()")
    op.execute("DROP POLICY IF EXISTS platform_access ON tenants")
    op.execute("DROP POLICY IF EXISTS tenant_self ON tenants")
    op.execute("ALTER TABLE tenants NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tenants DISABLE ROW LEVEL SECURITY")
