"""State key and working directory derivation (docs/contracts/state-backend.md invariant 1, tenancy.md).

Every id must be a canonical lowercase UUID. A fixed id length is what makes the derived strings injective and
prefix-free: with variable-length ids, environment ``a`` would be a string prefix of environment ``ab``.
For UUID ids ``state_key`` returns the same string as ``TerraformAdapter.state_key``.
"""
from __future__ import annotations

import re

DEFAULT_WORK_ROOT = "/work"

_CANONICAL_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class InvalidIdentifierError(ValueError):
    """An id is not a canonical lowercase UUID and cannot be used in a state key or working directory."""


def _check(label: str, value: object) -> str:
    if not isinstance(value, str) or not _CANONICAL_UUID.fullmatch(value):
        raise InvalidIdentifierError(f"{label} id must be a canonical lowercase UUID")
    return value


def state_key(tenant_id: str, project_id: str, environment_id: str) -> str:
    """Return ``tenants/{tenant}/projects/{project}/envs/{environment}``."""
    tenant = _check("tenant", tenant_id)
    project = _check("project", project_id)
    environment = _check("environment", environment_id)
    return f"tenants/{tenant}/projects/{project}/envs/{environment}"


def work_dir(tenant_id: str, project_id: str, environment_id: str, run_id: str, root: str = DEFAULT_WORK_ROOT) -> str:
    """Return ``{root}/{tenant}/{project}/{environment}/{run}``."""
    if not isinstance(root, str) or not root.startswith("/") or ".." in root.split("/"):
        raise InvalidIdentifierError("work root must be an absolute path without '..' segments")
    tenant = _check("tenant", tenant_id)
    project = _check("project", project_id)
    environment = _check("environment", environment_id)
    run = _check("run", run_id)
    return f"{root.rstrip('/')}/{tenant}/{project}/{environment}/{run}"
