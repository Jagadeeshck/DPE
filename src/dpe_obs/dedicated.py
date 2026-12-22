"""Dedicated observability mode: an IaC component that provisions Elasticsearch and Kibana for one tenant."""
from __future__ import annotations

from typing import Any, Literal

from dpe.tenancy import TenantContext
from dpe_obs.query import safe_tenant_id
from dpe_obs.version import MIN_VERSION, is_supported

DEFAULT_STACK_VERSION = "9.6.0"


def observability_component(ctx: TenantContext, project: str, environment: str,
                            mode: Literal["shared", "dedicated"], stack_version: str = DEFAULT_STACK_VERSION
                            ) -> dict[str, Any] | None:
    """Return the ``observability`` component spec to add to a Blueprint, or None in shared mode.

    The spec feeds the provider modules; networking stays private and the resources carry the DPE tags.
    """
    if mode == "shared":
        return None
    if mode != "dedicated":
        raise ValueError("mode must be shared or dedicated")
    if not is_supported(stack_version):
        raise ValueError(f"Elasticsearch and Kibana {MIN_VERSION[0]}.{MIN_VERSION[1]} or later is required")
    tenant = safe_tenant_id(ctx.tenant_id)
    return {
        "type": "observability",
        "mode": "dedicated",
        "elasticsearch_version": stack_version,
        "kibana_version": stack_version,
        "public_access": False,
        "tags": {"dpe_tenant": tenant, "dpe_project": project, "dpe_environment": environment},
    }
