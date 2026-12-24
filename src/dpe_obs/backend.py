"""Observability backend selection and the status document of ``GET /v1/observability/status``.

Pilot: Elasticsearch and Kibana 9.6 are used directly (``elasticsearch``). DataObs is added later behind the same
gateway (``dataobs``) and writes to the same ``dataobs-{tenant}-*`` indices.
"""
from __future__ import annotations
import os
from typing import Any, Mapping, Protocol
from dpe.tenancy import TenantContext
from dpe_obs.registration import RegistrationResult, ResourceRegistration
from dpe_obs.version import VersionStatus
BACKENDS = ("elasticsearch", "dataobs")
DEFAULT_BACKEND = "elasticsearch"
SETTING = "DPE_OBSERVABILITY_BACKEND"
class ObservabilityBackend(Protocol):
    """Tenant setup and resource registration for one backend. ``DataObsRegistrationClient`` and
    ``ElasticsearchBackend`` both implement it."""
    def register_resources(self, ctx: TenantContext, project_id: str, environment: str,
                           resources: list[ResourceRegistration]) -> RegistrationResult: ...
def observability_backend(environ: Mapping[str, str] | None = None) -> str:
    """Read ``DPE_OBSERVABILITY_BACKEND``. Unset or empty means ``elasticsearch``; an unknown value is an error."""
    value = (environ if environ is not None else os.environ).get(SETTING, "").strip().lower() or DEFAULT_BACKEND
    if value not in BACKENDS:
        raise ValueError(f"{SETTING} must be one of {', '.join(BACKENDS)}")
    return value
def status_document(backend: str, versions: VersionStatus) -> dict[str, Any]:
    """The ``ObservabilityStatus`` body. Quality, lineage and pipelines need DataObs; with the direct
    Elasticsearch backend they are always false. Nothing is enabled unless the 9.6 gate is ``ok``."""
    if backend not in BACKENDS:
        raise ValueError("unknown observability backend")
    dataobs = backend == "dataobs"
    return {
        "backend": backend,
        "version": versions.elasticsearch_version,
        "status": versions.status,
        "capabilities": {
            "quality": dataobs and versions.status == "ok",
            "lineage": dataobs and versions.status == "ok",
            "pipelines": dataobs and versions.status == "ok",
            "slo": versions.feature_enabled("slo"),
            "alerting": versions.feature_enabled("alerting"),
            "anomaly": versions.feature_enabled("ml"),
        },
    }
