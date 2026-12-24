"""Host-side account recovery, like ``elasticsearch-reset-password``. It needs database access and has no HTTP route.

    python -m dpe_api.auth_cli reset-password <user> [--tenant <name-or-slug>] [--output-dir <dir>]
    python -m dpe_api.auth_cli reset-mfa <user> [--tenant <name-or-slug>]
    python -m dpe_api.auth_cli retire-key -- <kid>
    python -m dpe_api.auth_cli bootstrap

``reset-password`` sets a new generated one-time password, forces a change at next login (within 24 hours), clears
the lock, revokes the user's sessions and writes the audit event ``auth.password_reset`` with actor ``host-cli``. The
password is never printed: it is written to a new file (mode 0600) in ``--output-dir`` or ``DPE_BOOTSTRAP_DIR``, and
only the path is printed. ``reset-mfa`` removes the TOTP enrolment and the recovery codes (for an admin who lost
both), revokes the sessions and writes ``auth.mfa_reset``; an admin must enrol again at next login. ``retire-key``
ends the overlap of a rotated (non-active) signing key at once, after a key compromise. A user that does not exist
gives the same generic message as any other failure.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from dpe.tenancy import DEFAULT_TENANT_ID, ActorType, Role, TenantContext
from dpe_store.memory import TenantSuspendedError

from dpe_api.auth_realms import passwords

ACTOR = "host-cli"
NOT_RESET = "No account was reset. Check the user name and the database setting."


class ResetError(Exception):
    """The reset did not happen. The text is generic on purpose."""


def _ctx(tenant: Any) -> TenantContext:
    return TenantContext(tenant_id=tenant.id, user_id=ACTOR, role=Role.admin, tenant_status=tenant.status,
                         actor_type=ActorType.system)


def _find_user(repo: Any, username: str, tenant: str | None) -> tuple[Any, Any]:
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
    return found[0]


def reset_password(repo: Any, username: str, tenant: str | None = None) -> tuple[str, str]:
    """Reset one local user. Returns ``(tenant_id, one_time_password)``. Raises ``ResetError`` otherwise."""
    from dpe_api.auth_realms.login import ONE_TIME_PASSWORD_TTL

    tenant_row, user = _find_user(repo, username, tenant)
    password = passwords.generate_one_time_password()
    trepo = repo.for_tenant(_ctx(tenant_row))
    try:
        expires = datetime.now(timezone.utc) + ONE_TIME_PASSWORD_TTL
        trepo.local_users.update_password(user.id, passwords.hash_password(password), True, expires)
        trepo.auth_sessions.revoke_user(user.id, "password_reset")
        trepo.audit.append("auth.password_reset", "local_user", user.id, {"via": ACTOR})
    except TenantSuspendedError:
        raise ResetError(NOT_RESET) from None
    return tenant_row.id, password


def reset_mfa(repo: Any, username: str, tenant: str | None = None) -> str:
    """Remove a local user's TOTP enrolment and recovery codes. Returns the tenant id. Raises ``ResetError``."""
    tenant_row, user = _find_user(repo, username, tenant)
    trepo = repo.for_tenant(_ctx(tenant_row))
    try:
        trepo.local_users.set_mfa(user.id, None, False, [])
        trepo.auth_sessions.revoke_user(user.id, "mfa_reset")
        trepo.audit.append("auth.mfa_reset", "local_user", user.id, {"via": ACTOR})
    except TenantSuspendedError:
        raise ResetError(NOT_RESET) from None
    return tenant_row.id


def retire_key(repo: Any, kid: str) -> None:
    """Retire a non-active signing key now. The active key must be rotated away first."""
    keys = repo.platform.signing_keys
    key = keys.get_by_kid(kid)
    if key is None or key.status == "active":
        raise ResetError("No key was retired. Give the kid of a rotated key; rotate the active key first.")
    keys.set_status(kid, "retired")
    default = repo.platform.tenants.get(DEFAULT_TENANT_ID)
    if default is not None:
        try:
            repo.for_tenant(_ctx(default)).audit.append("auth.signing_key_retired", "signing_key", kid,
                                                        {"via": ACTOR})
        except TenantSuspendedError:
            pass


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
    reset.add_argument("--output-dir", default=None,
                       help="directory for the one-time password file (default: DPE_BOOTSTRAP_DIR)")
    mfa = sub.add_parser("reset-mfa", help="remove a local user's TOTP enrolment and recovery codes")
    mfa.add_argument("user")
    mfa.add_argument("--tenant", default=None, help="tenant name or slug, when the user name exists in several")
    retire = sub.add_parser("retire-key", help="end the overlap of a rotated signing key now")
    retire.add_argument("kid")
    sub.add_parser("bootstrap", help="create the first admins when no local user exists")
    args = parser.parse_args(argv)
    try:
        if args.command == "reset-password":
            directory = args.output_dir or os.environ.get("DPE_BOOTSTRAP_DIR", "").strip()
            if not directory:
                raise ResetError("Give --output-dir or set DPE_BOOTSTRAP_DIR: the password is written to a file.")
        repo = repo_factory()
        if args.command == "reset-password":
            from dpe_api.auth_realms.login import write_one_time_password_file

            _, password = reset_password(repo, args.user, args.tenant)
            path = write_one_time_password_file(directory, args.user, password)
            print(f"New one-time password for {args.user} written to {path}")
            print("Read it, then delete the file. The user must change it within 24 hours and sign in again.")
            return 0
        if args.command == "reset-mfa":
            reset_mfa(repo, args.user, args.tenant)
            print(f"MFA removed for {args.user}. The user must enrol again at next login.")
            return 0
        if args.command == "retire-key":
            retire_key(repo, args.kid)
            print(f"Signing key {args.kid} retired.")
            return 0
        from dpe_api.auth_realms.bootstrap import run_bootstrap
        from dpe_api.auth_realms.services import build_realm_services
        from dpe_api.dependencies import get_secret_resolver

        for path in run_bootstrap(build_realm_services(repo, get_secret_resolver())):
            print(f"Bootstrap one-time password written to {path}")
        return 0
    except ResetError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
