"""Authentication hardening: MFA and signing key on sessions, pending delivery of bootstrap accounts.

Revision ID: 0011
Revises: 0010

Backward compatible with the previous application version: yes. Both new columns have defaults, and the previous
version never writes the new user status.

1. ``auth_sessions.mfa_verified`` (boolean, default false): the session passed the second factor. Existing sessions
   become false, so an admin session created before this migration is asked for MFA once (401 ``mfa_required``).
2. ``auth_sessions.signing_kid`` (nullable): the key that signed the latest access token of the family. Existing rows
   stay NULL and are not checked against key retirement.
3. ``local_users.status`` also allows ``pending_delivery``: a bootstrap account whose one-time password has not been
   delivered yet. Such an account cannot sign in; the next bootstrap run delivers it and makes it active.

Forward-only in production. ``downgrade()`` is for tests and local use.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("auth_sessions", sa.Column("mfa_verified", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("auth_sessions", sa.Column("signing_kid", sa.Text, nullable=True))
    op.drop_constraint("ck_local_users_status", "local_users", type_="check")
    op.create_check_constraint("ck_local_users_status", "local_users",
                               "status IN ('active', 'disabled', 'pending_delivery')")


def downgrade() -> None:
    op.execute("UPDATE local_users SET status = 'disabled' WHERE status = 'pending_delivery'")
    op.drop_constraint("ck_local_users_status", "local_users", type_="check")
    op.create_check_constraint("ck_local_users_status", "local_users", "status IN ('active', 'disabled')")
    op.drop_column("auth_sessions", "signing_kid")
    op.drop_column("auth_sessions", "mfa_verified")
