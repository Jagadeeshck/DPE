"""``GET /v1/observability/status`` and ``GET /v1/providers`` (pilot: Elasticsearch direct, validated flag)."""
from __future__ import annotations
from typing import Any
from fastapi import APIRouter, Depends
from dpe.tenancy import TenantContext
from dpe_api.blueprints import get_provider_registry
from dpe_api.guards import Permission, require
from dpe_obs.backend import observability_backend, status_document
from dpe_obs.es_http import environment_version_status
from dpe_obs.version import VersionStatus
from dpe_providers.registry import ProviderRegistry
router = APIRouter(prefix="/v1")
def get_version_status() -> VersionStatus:
    """The 9.6 version gate. The URLs must be https outside local dev mode. Tests override this dependency."""
    return environment_version_status()
@router.get("/observability/status")
def observability_status(ctx: TenantContext = Depends(require(Permission.read)),
                         versions: VersionStatus = Depends(get_version_status)) -> dict[str, Any]:
    return status_document(observability_backend(), versions)
@router.get("/providers")
def list_providers(ctx: TenantContext = Depends(require(Permission.read)),
                   registry: ProviderRegistry = Depends(get_provider_registry)) -> list[dict[str, Any]]:
    return [{"provider_id": p.provider_id, "contract_version": p.contract_version, "validated": p.validated,
             "capabilities": [{"component": c.component.value, "modes": sorted(c.modes)} for c in p.capabilities]}
            for p in registry.list()]
