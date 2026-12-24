"""First-start bootstrap: the internal realms, the platform realm and the first admins.

Runs only when the default tenant has no local user. It creates ``admin`` (first admin of the default tenant, with the
role mapping ``local:admin`` bound to the native realm id and the user id) and ``platform-admin`` (operator of the
platform chain). Each gets a generated one-time password that expires after 24 hours. Both accounts must change the
password and enrol TOTP at first login.

The passwords are never printed or logged. Each one is delivered to exactly one place:

- ``admin``: the secret reference ``DPE_BOOTSTRAP_ADMIN_SECRET_REF`` (default-tenant scope, JSON ``{"admin": ...}``),
  else a new file in ``DPE_BOOTSTRAP_DIR``.
- ``platform-admin``: the secret reference ``DPE_BOOTSTRAP_PLATFORM_SECRET_REF`` (platform scope), else a new file in
  ``DPE_BOOTSTRAP_DIR``.

Files are created with mode 0600 in a 0700 directory, and only their paths are logged. In development mode the
directory defaults to ``.dpe/bootstrap`` under the working directory. When an account has no destination the
bootstrap does nothing and logs which setting is missing, so the accounts are created on a later start.

Atomic delivery: the accounts are created as ``pending_delivery`` (they cannot sign in), the passwords are delivered,
and only then are the accounts made active. If delivery fails the accounts stay pending and the next start gives them
new passwords and delivers again, so bootstrap never leaves accounts nobody can reach. Delivering to a file or secret
that already exists from a failed run is safe: files are new each time and a secret is overwritten.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping

from dpe.secrets import parse_dev_mode
from dpe.telemetry import scrub_text
from dpe.tenancy import DEFAULT_TENANT_ID
from dpe_store.models_ext import PLATFORM_SECRET_SCOPE
from dpe_store.protocol import ConflictError

from . import passwords
from .login import ONE_TIME_PASSWORD_TTL, PLATFORM_REALM_NAME, write_one_time_password_file
from .realms import ensure_tenant_realms, local_realm, system_ctx
from .role_mapping import local_user_rules
from .secret_store import parse_secret_ref
from .services import RealmServices

FIRST_ADMIN = "admin"
PLATFORM_ADMIN = "platform-admin"
DEV_BOOTSTRAP_DIR = os.path.join(".dpe", "bootstrap")

log = logging.getLogger("dpe.auth")


class NoDestination(Exception):
    """A one-time password would have nowhere safe to go."""


def destinations(env: Mapping[str, str] | None = None) -> dict[str, tuple[str, str]]:
    """``{username: (kind, target)}`` with kind ``ref`` or ``dir``. Raises ``NoDestination`` naming the setting."""
    source = os.environ if env is None else env
    directory = source.get("DPE_BOOTSTRAP_DIR", "").strip() or (DEV_BOOTSTRAP_DIR if parse_dev_mode(source) else "")
    result: dict[str, tuple[str, str]] = {}
    for username, setting in ((FIRST_ADMIN, "DPE_BOOTSTRAP_ADMIN_SECRET_REF"),
                              (PLATFORM_ADMIN, "DPE_BOOTSTRAP_PLATFORM_SECRET_REF")):
        ref = source.get(setting, "").strip()
        if ref:
            result[username] = ("ref", ref)
        elif directory:
            result[username] = ("dir", directory)
        else:
            raise NoDestination(f"set {setting} or DPE_BOOTSTRAP_DIR")
    return result


def bootstrap(services: RealmServices) -> dict[str, str]:
    """Create the first accounts when none exist, as ``pending_delivery`` (they cannot sign in yet). Returns
    ``{username: one_time_password}`` (empty when nothing was done). The caller delivers the passwords, calls
    ``activate`` and drops them.

    When an earlier run created the accounts but could not deliver the passwords (both are still pending), this run
    gives them new passwords and returns those, so a failed delivery never leaves an account nobody can reach."""
    repo = services.repo
    tenant = repo.platform.tenants.get(DEFAULT_TENANT_ID)
    if tenant is None:
        return {}
    trepo = repo.for_tenant(system_ctx(tenant, "bootstrap"))
    existing = trepo.local_users.list()
    if existing and any(u.status != "pending_delivery" for u in existing):
        return {}
    ensure_tenant_realms(services, tenant)
    if not repo.platform.realms.list_platform():
        repo.platform.realms.create_platform("native", PLATFORM_REALM_NAME, {"operators": [PLATFORM_ADMIN]})
    created: dict[str, str] = {}
    expires = services.clock() + ONE_TIME_PASSWORD_TTL
    try:
        users = {}
        for username in (FIRST_ADMIN, PLATFORM_ADMIN):
            password = passwords.generate_one_time_password()
            user = trepo.local_users.get_by_username(username)
            if user is None:
                user = trepo.local_users.create(username, "", passwords.hash_password(password), True, expires,
                                                "pending_delivery")
            else:
                user = trepo.local_users.update_password(user.id, passwords.hash_password(password), True, expires)
            users[username] = user
            created[username] = password
        if not any(m.name == f"local:{FIRST_ADMIN}" for m in trepo.role_mappings.list()):
            trepo.role_mappings.create(
                f"local:{FIRST_ADMIN}", ["admin"], local_user_rules(local_realm(trepo).id, users[FIRST_ADMIN].id))
    except ConflictError:
        return {}  # another replica bootstrapped at the same moment
    return created


def activate(services: RealmServices) -> int:
    """Make the pending bootstrap accounts active once their passwords are delivered. Returns how many."""
    tenant = services.repo.platform.tenants.get(DEFAULT_TENANT_ID)
    if tenant is None:
        return 0
    trepo = services.repo.for_tenant(system_ctx(tenant, "bootstrap"))
    pending = [u for u in trepo.local_users.list() if u.status == "pending_delivery"]
    for user in pending:
        trepo.local_users.set_status(user.id, "active")
    return len(pending)


def deliver(services: RealmServices, values: dict[str, str], targets: dict[str, tuple[str, str]]) -> list[str]:
    """Write each password to its destination. Returns the file paths written (never the passwords)."""
    paths: list[str] = []
    try:
        for username, password in values.items():
            kind, target = targets[username]
            if kind == "ref":
                scope = PLATFORM_SECRET_SCOPE if username == PLATFORM_ADMIN else DEFAULT_TENANT_ID
                services.secrets.write(parse_secret_ref(target, scope), json.dumps({username: password}))
            else:
                paths.append(write_one_time_password_file(target, username, password))
    except Exception:
        for path in paths:  # the passwords of this attempt are void: the next run creates new ones
            try:
                os.remove(path)
            except OSError:
                pass
        raise
    return paths


def run_bootstrap(services: RealmServices, env: Mapping[str, str] | None = None) -> list[str]:
    """Bootstrap and deliver. A failure is logged without detail and never stops the API. Returns the file paths."""
    try:
        targets = destinations(env)
    except NoDestination as exc:
        log.error("auth bootstrap skipped: %s", exc)
        return []
    try:
        created = bootstrap(services)
        paths = deliver(services, created, targets) if created else []
        if created:
            activate(services)  # only after every password reached its destination
        for path in paths:
            log.warning("auth bootstrap one-time password written to %s (valid 24 hours)", path)
        return paths
    except Exception as exc:
        log.error("auth bootstrap failed: %s. The accounts stay pending_delivery and cannot sign in; the next start "
                  "delivers new one-time passwords", scrub_text(type(exc).__name__))
        return []


__all__ = ["FIRST_ADMIN", "PLATFORM_ADMIN", "activate", "bootstrap", "deliver", "destinations", "run_bootstrap"]
