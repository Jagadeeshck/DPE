"""``GET /v1/observability/status`` and ``GET /v1/providers`` (pilot: Elasticsearch direct, validated flag)."""
from __future__ import annotations
import json
import os
import urllib.request
from typing import Any, Callable
from fastapi import APIRouter, Depends
from dpe.tenancy import TenantContext
from dpe_api.blueprints import get_provider_registry
from dpe_api.guards import Permission, require
from dpe_obs.backend import observability_backend, status_document
from dpe_obs.version import VersionStatus, detect_versions
from dpe_providers.registry import ProviderRegistry
router = APIRouter(prefix="/v1")
FETCH_TIMEOUT_SECONDS = 3.0
def _fetch(url_env: str, path: str) -> Callable[[], dict[str, Any]]:
    """GET ``path`` on the URL named by ``url_env``. The API key is read from the environment variable named by
    ``DPE_ELASTICSEARCH_API_KEY_ENV`` (a name, not a value). An unset URL raises, which the gate reports as degraded."""
    def call() -> dict[str, Any]:
        base = os.environ.get(url_env, "").strip()
        if not base.startswith(("http://", "https://")):
            raise RuntimeError("not configured")
        request = urllib.request.Request(base.rstrip("/") + path)
        key_env = os.environ.get("DPE_ELASTICSEARCH_API_KEY_ENV", "").strip()
        if key_env and os.environ.get(key_env):
            request.add_header("Authorization", "ApiKey " + os.environ[key_env])
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:  # noqa: S310 - http(s) only
            return json.loads(response.read(1_000_000))
    return call
def get_version_status() -> VersionStatus:
    """The 9.6 version gate. Tests override this dependency with a fixed ``VersionStatus``."""
    return detect_versions(_fetch("DPE_ELASTICSEARCH_URL", "/"), _fetch("DPE_KIBANA_URL", "/api/status"))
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
