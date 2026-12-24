"""Observability backend selection and the status document of ``GET /v1/observability/status``.

Pilot: Elasticsearch and Kibana 9.6 are used directly (``elasticsearch``). DataObs is added later behind the same
gateway (``dataobs``) and writes to the same ``dataobs-{tenant}-*`` indices.
"""
from __future__ import annotations
import os
from typing import Any, Callable, Mapping, Protocol
from dpe.tenancy import TenantContext
from dpe_obs.registration import (
    DataObsRegistrationClient, RegistrationResult, RegistrationTransport, ResourceRegistration,
)
from dpe_obs.license import LicenseStatus, capability_reasons, license_allows
from dpe_obs.version import VersionStatus
BACKENDS = ("elasticsearch", "dataobs")
DEFAULT_BACKEND = "elasticsearch"
SETTING = "DPE_OBSERVABILITY_BACKEND"
MODES = ("external", "bundled")
DEFAULT_MODE = "external"
MODE_SETTING = "DPE_ELASTICSEARCH_MODE"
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
def elasticsearch_mode(environ: Mapping[str, str] | None = None) -> str:
    """Read ``DPE_ELASTICSEARCH_MODE``: ``bundled`` (the stack ships Elasticsearch and Kibana, pilot) or ``external``
    (customer-supplied endpoints, default). Any other value is an error that names the setting, not the value."""
    value = (environ if environ is not None else os.environ).get(MODE_SETTING, "").strip().lower() or DEFAULT_MODE
    if value not in MODES:
        raise ValueError(f"{MODE_SETTING} must be one of {', '.join(MODES)}")
    return value


def validate_observability_settings(environ: Mapping[str, str] | None = None) -> None:
    """Fail fast on a bad ``DPE_OBSERVABILITY_BACKEND`` or ``DPE_ELASTICSEARCH_MODE``. Raises ``ValueError`` with a
    message that names the setting and never echoes its value."""
    env = environ if environ is not None else os.environ
    observability_backend(env)
    elasticsearch_mode(env)


def build_backend(environ: Mapping[str, str] | None = None, resources_for: Callable[[TenantContext], Any] | None = None,
                  dataobs_transport: RegistrationTransport | None = None) -> ObservabilityBackend | None:
    """The backend chosen by ``DPE_OBSERVABILITY_BACKEND``. ``elasticsearch`` needs ``resources_for`` (the tenant's
    Platform_Resource repository) and https URLs for Elasticsearch and Kibana; ``dataobs`` needs a transport.
    Returns ``None`` when the chosen backend is not configured."""
    env = environ if environ is not None else os.environ
    if observability_backend(env) == "dataobs":
        return DataObsRegistrationClient(dataobs_transport) if dataobs_transport is not None else None
    from dpe_obs.es_backend import ElasticsearchBackend
    from dpe_obs.es_http import build_clients
    clients = build_clients(env)
    if clients is None or resources_for is None:
        return None
    return ElasticsearchBackend(clients[0], clients[1], resources_for)
def status_document(backend: str, versions: VersionStatus, license: LicenseStatus | None = None,
                    mode: str = DEFAULT_MODE) -> dict[str, Any]:
    """The ``ObservabilityStatus`` body. Quality, lineage and pipelines need DataObs; with the direct
    Elasticsearch backend they are always false. Nothing is enabled unless the 9.6 gate is ``ok``. Alerting, SLO and
    anomaly detection also need a license that allows them (an active trial, platinum or enterprise); an unreadable
    license (``None``) disables them with reason ``license_unknown``. Never raises for license problems."""
    if backend not in BACKENDS:
        raise ValueError("unknown observability backend")
    if mode not in MODES:
        raise ValueError("unknown elasticsearch mode")
    dataobs = backend == "dataobs"
    ok = versions.status == "ok"
    reasons = capability_reasons(license, versions)
    capabilities = {
        "quality": dataobs and ok,
        "lineage": dataobs and ok,
        "pipelines": dataobs and ok,
        "slo": versions.feature_enabled("slo") and license_allows(license, "slo"),
        "alerting": versions.feature_enabled("alerting") and license_allows(license, "alerting"),
        "anomaly": versions.feature_enabled("ml") and license_allows(license, "anomaly"),
    }
    return {
        "backend": backend,
        "version": versions.elasticsearch_version,
        "status": versions.status,
        "capabilities": capabilities,
        "mode": mode,
        "pilot_only": mode == "bundled",
        "license": ({"type": license.type, "status": license.status, "expires_at": license.expires_at}
                    if license is not None else None),
        "capability_reasons": reasons,
        "reason": next(iter(reasons.values()), None),
    }
