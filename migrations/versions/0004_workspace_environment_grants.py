"""Grant workspace update and delete and environment delete to the application role.

Revision ID: 0004
Revises: 0003

Backward compatible with the previous application version: yes. This only widens privileges, and the previous
version does not use them.

``downgrade()`` is for tests and local use only. It revokes the grants added here.

``dpe_app`` gains UPDATE and DELETE on ``workspaces`` and DELETE on ``environments`` (UPDATE already existed). The
tables keep forced row-level security, so a statement only reaches rows of the tenant in ``app.tenant_id``. Nothing
else changes: blueprints and audit events stay without update and delete grants.
"""
from __future__ import annotations

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT UPDATE, DELETE ON workspaces TO dpe_app")
    op.execute("GRANT DELETE ON environments TO dpe_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE, DELETE ON workspaces FROM dpe_app")
    op.execute("REVOKE DELETE ON environments FROM dpe_app")
