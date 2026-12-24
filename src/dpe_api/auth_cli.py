"""Host-side account recovery, like ``elasticsearch-reset-password``. It needs database access and has no HTTP route.

    python -m dpe_api.auth_cli reset-password <user> [--tenant <name-or-slug>]
    python -m dpe_api.auth_cli bootstrap

``reset-password`` sets a new generated one-time password (printed once), forces a change at next login, clears the
lock, revokes the user's sessions and writes the audit event ``auth.password_reset`` with actor ``host-cli``. A user
that does not exist gives the same generic message as any other failure.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from typing import Any

from dpe.tenancy import ActorType, Role, TenantContext
from dpe_store.memory import TenantSuspendedError

from dpe_api.auth_realms import passwords

ACTOR = "host-cli"
NOT_RESET = "No account was reset. Check the user name and the database setting."


class ResetError(Exception):
    """The reset did not happen. The text is generic on purpose."""


def _ctx(tenant: Any) -> TenantContext:
    return TenantContext(tenant_id=tenant.id, user_id=ACTOR, role=Role.admin, tenant_status=tenant.status,
                         actor_type=ActorType.system)


def reset_password(repo: Any, username: str, tenant: str | None = None) -> tuple[str, str]:
    """Reset one local user. Returns ``(tenant_id, one_time_password)``. Raises ``ResetError`` otherwise."""
    wanted = (tenant or "").strip().lower()
    found: list[tuple[Any, Any]] = []
    for candidate in repo.platform.tenants.list():
        if wanted and wanted not in (candidate.id.lower(), candidate.name.lower(),
                                     str((candidate.settings or {}).get("slug", "")).lower()):
            continue
        user = repo.for_tenant(_ctx(candidate)).local_users.get_by_username(username)
        if user is not None:
            found.append((candidate, user))
    if len(found) != 1:
        raise ResetError(NOT_RESET)  # unknown user and an ambiguous user look the same
    tenant_row, user = found[0]
    password = passwords.generate_one_time_password()
    trepo = repo.for_tenant(_ctx(tenant_row))
    try:
        trepo.local_users.update_password(user.id, passwords.hash_password(password), True)
        trepo.auth_sessions.revoke_user(user.id, "password_reset")
        trepo.audit.append("auth.password_reset", "local_user", user.id, {"via": ACTOR})
    except TenantSuspendedError:
        raise ResetError(NOT_RESET) from None
    return tenant_row.id, password


def _open_repo() -> Any:
    url = os.environ.get("DPE_DATABASE_URL")
    if not url:
        raise ResetError("DPE_DATABASE_URL is required: this command works on the database, not over HTTP.")
    from dpe_store.postgres import PostgresRepository

    return PostgresRepository(url)


def main(argv: list[str] | None = None, repo_factory: Callable[[], Any] = _open_repo) -> int:
    parser = argparse.ArgumentParser(prog="python -m dpe_api.auth_cli")
    sub = parser.add_subparsers(dest="command", required=True)
    reset = sub.add_parser("reset-password", help="set a new one-time password for a local user")
    reset.add_argument("user")
    reset.add_argument("--tenant", default=None, help="tenant name or slug, when the user name exists in several")
    sub.add_parser("bootstrap", help="create the first admins when no local user exists")
    args = parser.parse_args(argv)
    try:
        repo = repo_factory()
        if args.command == "reset-password":
            _, password = reset_password(repo, args.user, args.tenant)
            print(f"New one-time password for {args.user}: {password}")
            print("It is shown once. The user must change it and has to sign in again.")
            return 0
        from dpe_api.auth_realms.bootstrap import run_bootstrap
        from dpe_api.auth_realms.services import build_realm_services
        from dpe_api.dependencies import get_secret_resolver

        run_bootstrap(build_realm_services(repo, get_secret_resolver()))
        return 0
    except ResetError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
