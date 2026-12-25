"""Dependencies of the SRE routes. Tests override these through ``app.dependency_overrides``.
SLOs, alert rules, anomaly jobs, on-call schedules, standing approvals, runbooks, handover reports, alert groups and
the Night_Shift state live in the repository (``tenant_repo.sre``), so API replicas and the scheduled worker share
them and they survive a restart. ``SreSync`` applies the desired state to Kibana and records the result per item.
"""
from __future__ import annotations
from typing import Any
from fastapi import Depends
from dpe.tenancy import TenantContext
from dpe_api.dependencies import get_repository
from dpe_api.governance.profiles import is_production
from dpe_api.routes_observability import get_version_status
from dpe_obs.es_http import build_clients
from dpe_obs.gateway import CircuitBreaker
from dpe_obs.sre.management import SreManager
from dpe_obs.sre.persistent import RepositorySre
from dpe_obs.sre.sync import SreSync
from dpe_obs.version import VersionStatus
class RepositoryProfileLookup:
    """``ProfileLookup`` over the governance profiles. Unknown and production environments fail closed."""
    def __init__(self, repo: Any) -> None:
        self._repo = repo
    def allows_standing_approvals(self, ctx: TenantContext, environment_id: str) -> bool:
        tenant_repo = self._repo.for_tenant(ctx)
        environment = tenant_repo.environments.get(environment_id)
        if environment is None or is_production(environment.type):
            return False
        profile = tenant_repo.governance_profiles.get(environment_id) or tenant_repo.governance_profiles.get(None)
        return bool(profile is not None and profile.allow_standing_approvals)
class TenantAuditSink:
    """``AuditSink`` over the tenant's append-only audit log."""
    def __init__(self, tenant_repo: Any) -> None:
        self._repo = tenant_repo
    def append(self, action: str, resource_type: str, resource_id: str, metadata: dict[str, Any]) -> Any:
        return self._repo.audit.append(action, resource_type, resource_id, metadata)
class UnavailableKibana:
    """Used when Kibana is not configured: every call fails, so the manager reports ``degraded``."""
    def _fail(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("kibana is not configured")
    put_alert_rule = put_ml_job = put_slo = create_case = _fail
_breaker = CircuitBreaker()  # shared so repeated failures open it across requests
def get_sre_repository(repo: Any = Depends(get_repository)) -> RepositorySre:
    return RepositorySre(repo)
def get_profile_lookup(repo: Any = Depends(get_repository)) -> RepositoryProfileLookup:
    return RepositoryProfileLookup(repo)
def get_sre_manager(versions: VersionStatus = Depends(get_version_status)) -> SreManager:
    clients = build_clients()
    client: Any = clients[1] if clients is not None else UnavailableKibana()
    return SreManager(client, lambda: versions, _breaker)
def get_sre_sync(manager: SreManager = Depends(get_sre_manager), repo: Any = Depends(get_repository)) -> SreSync:
    return SreSync(manager, lambda ctx: repo.for_tenant(ctx).sre)
