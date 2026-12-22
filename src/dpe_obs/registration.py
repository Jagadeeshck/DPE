"""Register Platform_Resources with DataObs after a successful apply. Failures never fail the run."""
from __future__ import annotations

import logging
from typing import Any, Protocol

from pydantic import BaseModel

from dpe.tenancy import TenantContext
from dpe_obs.query import kibana_space_id, safe_tenant_id
from dpe_obs.redact import redact_text

logger = logging.getLogger(__name__)


class RegistrationTransport(Protocol):
    def post(self, path: str, payload: dict[str, Any], timeout: float) -> None: ...


class ResourceRegistration(BaseModel):
    resource_id: str
    component: str
    component_type: str
    identifiers: dict[str, str] = {}


class RegistrationResult(BaseModel):
    registered: list[str] = []
    failed: list[str] = []


class DataObsRegistrationClient:
    def __init__(self, transport: RegistrationTransport, timeout_seconds: float = 5.0) -> None:
        self._transport = transport
        self._timeout = timeout_seconds

    def register_resources(self, ctx: TenantContext, project_id: str, environment: str,
                           resources: list[ResourceRegistration]) -> RegistrationResult:
        tenant = safe_tenant_id(ctx.tenant_id)
        result = RegistrationResult()
        for resource in resources:
            payload = {
                "dpe.tenant": tenant, "dpe.project": project_id, "dpe.environment": environment,
                "dpe.component": resource.component, "dpe.resource_id": resource.resource_id,
                "component_type": resource.component_type, "identifiers": resource.identifiers,
                "kibana_space": kibana_space_id(ctx),
            }
            try:
                self._transport.post("/v1/resources", payload, self._timeout)
                result.registered.append(resource.resource_id)
            except Exception as exc:  # noqa: BLE001 - registration is best effort
                logger.warning("DataObs registration failed (%s): %s", type(exc).__name__, redact_text(str(exc)))
                result.failed.append(resource.resource_id)
        return result
