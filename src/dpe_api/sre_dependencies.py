"""Dependencies of the SRE routes. Tests override these through ``app.dependency_overrides``.

Known limitation (pilot): SRE records (SLOs, alert rules, anomaly jobs, on-call schedules, standing approvals,
handover reports) live in process memory. There are no PostgreSQL SRE tables and no migration yet, so these records
are lost on restart and are not shared between API replicas.
"""
from __future__ import annotations
import threading
from typing import Any, Generic, TypeVar
from fastapi import Depends
from pydantic import BaseModel
from dpe.tenancy import TenantContext
from dpe_api.dependencies import get_repository
from dpe_api.governance.profiles import is_production
from dpe_api.routes_observability import get_version_status
from dpe_obs.es_http import build_clients
from dpe_obs.gateway import CircuitBreaker
from dpe_obs.sre.management import SreManager
from dpe_obs.sre.memory import InMemorySreRepository
from dpe_obs.version import VersionStatus
T = TypeVar("T", bound=BaseModel)
class TenantConfigTable(Generic[T]):
    """Tenant-bound, id-keyed records that have no ``tenant_id`` of their own (SLOs, alert rules, anomaly jobs)."""
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rows: dict[str, dict[str, T]] = {}
    def list(self, ctx: TenantContext) -> list[T]:
        with self._lock:
            return [r.model_copy(deep=True) for r in self._rows.get(ctx.tenant_id, {}).values()]
    def replace(self, ctx: TenantContext, items: list[T]) -> list[T]:
        with self._lock:
            self._rows[ctx.tenant_id] = {getattr(i, "id"): i.model_copy(deep=True) for i in items}
            return self.list(ctx)
class SreConfigStore:
    def __init__(self) -> None:
        self.slos: TenantConfigTable[Any] = TenantConfigTable()
        self.alert_rules: TenantConfigTable[Any] = TenantConfigTable()
        self.anomaly_jobs: TenantConfigTable[Any] = TenantConfigTable()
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
_sre_repository = InMemorySreRepository()
_sre_config = SreConfigStore()
_breaker = CircuitBreaker()  # shared so repeated failures open it across requests
def get_sre_repository() -> InMemorySreRepository:
    return _sre_repository
def get_sre_config() -> SreConfigStore:
    return _sre_config
def get_profile_lookup(repo: Any = Depends(get_repository)) -> RepositoryProfileLookup:
    return RepositoryProfileLookup(repo)
def get_sre_manager(versions: VersionStatus = Depends(get_version_status)) -> SreManager:
    clients = build_clients()
    client: Any = clients[1] if clients is not None else UnavailableKibana()
    return SreManager(client, lambda: versions, _breaker)
