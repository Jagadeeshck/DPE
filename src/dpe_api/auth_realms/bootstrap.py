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
    """Create the first accounts when none exist. Returns ``{username: one_time_password}`` (empty when nothing was
    done). The caller must deliver the passwords and drop them."""
    repo = services.repo
    tenant = repo.platform.tenants.get(DEFAULT_TENANT_ID)
    if tenant is None:
        return {}
    trepo = repo.for_tenant(system_ctx(tenant, "bootstrap"))
    if trepo.local_users.list():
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
            users[username] = trepo.local_users.create(username, "", passwords.hash_password(password), True, expires)
            created[username] = password
        trepo.role_mappings.create(
            f"local:{FIRST_ADMIN}", ["admin"], local_user_rules(local_realm(trepo).id, users[FIRST_ADMIN].id))
    except ConflictError:
        return {}  # another replica bootstrapped at the same moment
    return created


def deliver(services: RealmServices, values: dict[str, str], targets: dict[str, tuple[str, str]]) -> list[str]:
    """Write each password to its destination. Returns the file paths written (never the passwords)."""
    paths: list[str] = []
    for username, password in values.items():
        kind, target = targets[username]
        if kind == "ref":
            scope = PLATFORM_SECRET_SCOPE if username == PLATFORM_ADMIN else DEFAULT_TENANT_ID
            services.secrets.write(parse_secret_ref(target, scope), json.dumps({username: password}))
        else:
            paths.append(write_one_time_password_file(target, username, password))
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
        for path in paths:
            log.warning("auth bootstrap one-time password written to %s (valid 24 hours)", path)
        return paths
    except Exception as exc:
        log.error("auth bootstrap failed: %s", scrub_text(type(exc).__name__))
        return []


__all__ = ["FIRST_ADMIN", "PLATFORM_ADMIN", "bootstrap", "deliver", "destinations", "run_bootstrap"]
