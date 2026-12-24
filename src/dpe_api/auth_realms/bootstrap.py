"""First-start bootstrap: the internal realms, the platform realm and the first admins.

Runs only when the default tenant has no local user. It creates ``admin`` (first admin of the default tenant, with the
role mapping ``local:admin``) and ``platform-admin`` (operator of the platform chain). Each gets a generated one-time
password that is delivered once, by printing it to stdout or by writing it to the secret reference in
``DPE_BOOTSTRAP_ADMIN_SECRET_REF``. Both accounts must change the password and enrol TOTP at first login.
"""
from __future__ import annotations

import logging
import os

from dpe.telemetry import scrub_text
from dpe.tenancy import DEFAULT_TENANT_ID
from dpe_store.protocol import ConflictError

from . import passwords
from .login import PLATFORM_REALM_NAME, deliver_one_time_password
from .realms import ensure_tenant_realms, system_ctx
from .services import RealmServices

FIRST_ADMIN = "admin"
PLATFORM_ADMIN = "platform-admin"
log = logging.getLogger("dpe.auth")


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
    try:
        for username in (FIRST_ADMIN, PLATFORM_ADMIN):
            password = passwords.generate_one_time_password()
            trepo.local_users.create(username, "", passwords.hash_password(password), True)
            created[username] = password
        trepo.role_mappings.create(
            f"local:{FIRST_ADMIN}", ["admin"], {"field": {"name": "username", "equals": FIRST_ADMIN}})
    except ConflictError:
        return {}  # another replica bootstrapped at the same moment
    return created


def run_bootstrap(services: RealmServices) -> None:
    """Bootstrap and deliver. A failure is logged without detail and never stops the API."""
    try:
        created = bootstrap(services)
        if created:
            deliver_one_time_password(services, os.environ.get("DPE_BOOTSTRAP_ADMIN_SECRET_REF"), created)
    except Exception as exc:
        log.error("auth bootstrap failed: %s", scrub_text(type(exc).__name__))


__all__ = ["FIRST_ADMIN", "PLATFORM_ADMIN", "bootstrap", "run_bootstrap"]
