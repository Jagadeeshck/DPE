"""``GET /v1/observability/status`` and ``GET /v1/providers`` (pilot: Elasticsearch direct, validated flag)."""
from __future__ import annotations
from typing import Any
from fastapi import APIRouter, Depends
from dpe.tenancy import TenantContext
from dpe_api.blueprints import get_provider_registry
from dpe_api.guards import Permission, require
from dpe_obs.backend import DEFAULT_BACKEND, DEFAULT_MODE, elasticsearch_mode, observability_backend, status_document
from dpe_obs.es_http import cached_license_status, environment_version_status
from dpe_obs.license import LicenseStatus
from dpe_obs.version import VersionStatus
from dpe_providers.registry import ProviderRegistry
router = APIRouter(prefix="/v1")
_license_probe = cached_license_status()
_ALL_CAPABILITIES = ("quality", "lineage", "pipelines", "slo", "alerting", "anomaly")
def get_version_status() -> VersionStatus:
    """The 9.6 version gate. The URLs must be https outside local dev mode. Tests override this dependency."""
    return environment_version_status()
def get_license_status() -> LicenseStatus | None:
    """The Elasticsearch license, re-read at most every 30 seconds. ``None`` when it cannot be read. Tests override
    this dependency."""
    return _license_probe()


@router.get("/observability/status")
def observability_status(ctx: TenantContext = Depends(require(Permission.read)),
                         versions: VersionStatus = Depends(get_version_status),
                         license: LicenseStatus | None = Depends(get_license_status)) -> dict[str, Any]:
    try:
        return status_document(observability_backend(), versions, license, elasticsearch_mode())
    except ValueError:  # a bad DPE_OBSERVABILITY_BACKEND or DPE_ELASTICSEARCH_MODE must not become a 500
        return {"backend": DEFAULT_BACKEND, "version": None, "status": "degraded",
                "capabilities": {name: False for name in _ALL_CAPABILITIES}, "mode": DEFAULT_MODE, "pilot_only": False,
                "license": None, "capability_reasons": {}, "reason": "invalid_backend_setting"}


@router.get("/providers")
def list_providers(ctx: TenantContext = Depends(require(Permission.read)),
                   registry: ProviderRegistry = Depends(get_provider_registry)) -> list[dict[str, Any]]:
    return [{"provider_id": p.provider_id, "contract_version": p.contract_version, "validated": p.validated,
             "capabilities": [{"component": c.component.value, "modes": sorted(c.modes)} for c in p.capabilities]}
            for p in registry.list()]
