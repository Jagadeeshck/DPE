"""SRE routes: SLOs, alert rules, anomaly jobs, Alert_Zero metrics, on-call schedules, standing approvals and
Night_Shift handover reports.

The tenant comes from the credential only. A ``tenant_id`` in a body that differs from it is a 403. Writes of rules,
jobs and SLOs go through ``SreManager`` (tenant-scoped ids, tenant filter, version gate); nothing is stored unless
every item was applied. No data is reported as ``no_data``, never as zeros or ``ok``.
"""
from __future__ import annotations
from datetime import datetime, timedelta
from typing import Annotated, Any, Callable
from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel, TypeAdapter, ValidationError
from dpe.tenancy import TenantContext
from dpe_api.dependencies import get_repository
from dpe_api.guards import Permission, check_body_tenant, require
from dpe_api.incidents.alert_signal import AlertSource, get_alert_source
from dpe_api.obs_dependencies import get_clock, get_obs_gateway
from dpe_api.routes_obs_reads import From, To, time_range
from dpe_api.routes_observability import get_license_status, get_version_status
from dpe_api.sre_dependencies import (
    RepositoryProfileLookup, SreConfigStore, TenantAuditSink, TenantConfigTable, get_profile_lookup, get_sre_config,
    get_sre_manager, get_sre_repository,
)
from dpe_obs.backend import elasticsearch_mode, observability_backend, status_document
from dpe_obs.license import LicenseStatus
from dpe_obs.models import GatewayResult, TimeRange
from dpe_obs.sre.alert_zero import AlertCorrelator
from dpe_obs.sre.approvals import StandingApprovalProhibited, create_standing_approval
from dpe_obs.sre.management import AlertRuleSpec, AnomalyJobSpec, SreManager
from dpe_obs.sre.memory import InMemorySreRepository
from dpe_obs.sre.models import Alert, OnCallSchedule, Slo, StandingApprovalRequest
from dpe_obs.sre.slo import compute_slo, parse_window
from dpe_obs.version import VersionStatus
router = APIRouter(prefix="/v1")
MAX_ITEMS = 100
ZERO_METRICS_WINDOW = timedelta(hours=24)
Items = Annotated[list[dict[str, Any]], Body(max_length=MAX_ITEMS)]
def _unprocessable(exc: ValidationError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                         detail=exc.errors(include_url=False, include_input=False, include_context=False))
def _parse_items(ctx: TenantContext, items: list[dict[str, Any]], model: type[BaseModel]) -> list[Any]:
    """Check every body ``tenant_id`` (403), drop it, then validate (422). Duplicate ids are a 409."""
    for item in items:
        check_body_tenant(ctx, item.get("tenant_id"))
    try:
        parsed = TypeAdapter(list[model]).validate_python([{k: v for k, v in i.items() if k != "tenant_id"}
                                                           for i in items])  # type: ignore[valid-type]
    except ValidationError as exc:
        raise _unprocessable(exc) from None
    ids = [p.id for p in parsed if getattr(p, "id", "")]
    if len(ids) != len(set(ids)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"code": "duplicate_id", "message": "ids in the list must be unique"})
    return parsed
def _require_capabilities(names: tuple[str, ...], versions: VersionStatus, license: LicenseStatus | None) -> None:
    """409 ``capability_unavailable`` with the status reason code when the license or backend cannot serve a feature.
    A version or connection problem is not a missing capability: the manager or gateway reports it."""
    try:
        document = status_document(observability_backend(), versions, license, elasticsearch_mode())
    except ValueError:
        return
    if versions.status != "ok":
        return
    for name in names:
        if not document["capabilities"].get(name, False):
            reason = document["capability_reasons"].get(name)
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
                "code": "capability_unavailable", "capability": name, "reason": reason,
                "message": f"{name} is not available" + (f" ({reason})" if reason else "")})
def _applied(result: GatewayResult[Any]) -> None:
    if result.observability_status == "ok":
        return
    if result.observability_status == "unsupported_version":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
            "code": "capability_unavailable", "reason": "version_unsupported",
            "message": "Elasticsearch and Kibana 9.6 or later are required"})
    raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail={
        "code": "observability_unavailable", "message": "Observability backend is not available"})
def _save(ctx: TenantContext, repo: Any, table: TenantConfigTable[Any], items: list[Any],
          apply: Callable[[Any], GatewayResult[Any]], kind: str) -> list[dict[str, Any]]:
    for item in items:  # reject a bad id before anything is sent
        try:
            SreManager._scoped_id(ctx, item.id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    for item in items:
        try:
            _applied(apply(item))
        except PermissionError:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="insufficient_role") from None
    saved = table.replace(ctx, items)
    TenantAuditSink(repo.for_tenant(ctx)).append(f"{kind}.updated", kind, ctx.tenant_id,
                                                 {"ids": sorted(i.id for i in saved)})
    return [i.model_dump(mode="json") for i in saved]
# -- SLOs ---------------------------------------------------------------------------------------------------------
@router.get("/slos")
def list_slos(ctx: TenantContext = Depends(require(Permission.read)), config: SreConfigStore = Depends(get_sre_config),
              gateway: Any = Depends(get_obs_gateway), clock: Callable[[], datetime] = Depends(get_clock),
              versions: VersionStatus = Depends(get_version_status),
              license: LicenseStatus | None = Depends(get_license_status)) -> list[dict[str, Any]]:
    _require_capabilities(("slo",), versions, license)
    now, out = clock(), []
    for slo in config.slos.list(ctx):
        body = slo.model_dump(mode="json")
        status_body: dict[str, Any] = {"status": "no_data"}
        try:
            window = parse_window(slo.window)
        except ValueError:
            window = None
        if window is not None:
            counts = getattr(gateway.slo_counts(ctx, slo.id, TimeRange(start=now - window, end=now)), "data", None)
            if counts is not None:
                computed = compute_slo(slo.target, counts.good, counts.total, slo.burn_threshold, slo.id)
                status_body = computed.model_dump(mode="json", exclude={"slo_id"}, exclude_none=True)
        out.append({**body, **status_body})
    return out
@router.put("/slos")
def put_slos(items: Items, ctx: TenantContext = Depends(require(Permission.admin)), repo=Depends(get_repository),
             config: SreConfigStore = Depends(get_sre_config), manager: SreManager = Depends(get_sre_manager),
             versions: VersionStatus = Depends(get_version_status),
             license: LicenseStatus | None = Depends(get_license_status)) -> list[dict[str, Any]]:
    slos = _parse_items(ctx, items, Slo)
    _require_capabilities(("slo", "alerting"), versions, license)
    return _save(ctx, repo, config.slos, slos, lambda s: manager.upsert_slo(ctx, s), "slo")
# -- alert rules and anomaly jobs ---------------------------------------------------------------------------------
@router.get("/alert-rules")
def list_alert_rules(ctx: TenantContext = Depends(require(Permission.read)),
                     config: SreConfigStore = Depends(get_sre_config)) -> list[dict[str, Any]]:
    return [r.model_dump(mode="json") for r in config.alert_rules.list(ctx)]
@router.put("/alert-rules")
def put_alert_rules(items: Items, ctx: TenantContext = Depends(require(Permission.admin)),
                    repo=Depends(get_repository), config: SreConfigStore = Depends(get_sre_config),
                    manager: SreManager = Depends(get_sre_manager), versions: VersionStatus = Depends(get_version_status),
                    license: LicenseStatus | None = Depends(get_license_status)) -> list[dict[str, Any]]:
    rules = _parse_items(ctx, items, AlertRuleSpec)
    _require_capabilities(("alerting",), versions, license)
    return _save(ctx, repo, config.alert_rules, rules, lambda r: manager.upsert_alert_rule(ctx, r), "alert_rule")
@router.get("/anomaly-jobs")
def list_anomaly_jobs(ctx: TenantContext = Depends(require(Permission.read)),
                      config: SreConfigStore = Depends(get_sre_config)) -> list[dict[str, Any]]:
    return [j.model_dump(mode="json") for j in config.anomaly_jobs.list(ctx)]
@router.put("/anomaly-jobs")
def put_anomaly_jobs(items: Items, ctx: TenantContext = Depends(require(Permission.admin)),
                     repo=Depends(get_repository), config: SreConfigStore = Depends(get_sre_config),
                     manager: SreManager = Depends(get_sre_manager),
                     versions: VersionStatus = Depends(get_version_status),
                     license: LicenseStatus | None = Depends(get_license_status)) -> list[dict[str, Any]]:
    jobs = _parse_items(ctx, items, AnomalyJobSpec)
    _require_capabilities(("anomaly",), versions, license)
    return _save(ctx, repo, config.anomaly_jobs, jobs, lambda j: manager.create_anomaly_job(ctx, j), "anomaly_job")
# -- Alert_Zero ---------------------------------------------------------------------------------------------------
class _ScratchIncidents:
    """Incident sink for a metrics read: counts groups in memory and opens no real incident."""
    class _Incident:
        def __init__(self, incident_id: str) -> None:
            self.id, self.state = incident_id, "open"
    def __init__(self) -> None:
        self._items: dict[str, Any] = {}
    def create(self, severity: str, title: str, resource_id: str | None = None, source_ref: str | None = None) -> Any:
        incident = self._Incident(f"scratch-{len(self._items)}")
        self._items[incident.id] = incident
        return incident
    def get(self, incident_id: str) -> Any:
        return self._items.get(incident_id)
    def list(self, state: Any = None) -> list[Any]:
        return list(self._items.values())
class _NoWindows:
    def approved_windows(self, ctx: TenantContext) -> list[Any]:
        return []
class _NoAudit:
    def append(self, action: str, resource_type: str, resource_id: str, metadata: dict[str, Any]) -> None:
        return None
@router.get("/alerts/zero-metrics")
def get_alert_zero_metrics(start: From = None, end: To = None, ctx: TenantContext = Depends(require(Permission.read)),
                           source: AlertSource = Depends(get_alert_source),
                           clock: Callable[[], datetime] = Depends(get_clock)) -> dict[str, Any]:
    window = time_range(clock, start, end, ZERO_METRICS_WINDOW)
    result = source.alerts(ctx, None, window.start)
    alerts = result.data
    if not alerts:  # degraded, unsupported or nothing fired: no metric is invented
        return {"status": "no_data", "observability_status": result.observability_status}
    correlator = AlertCorrelator(ctx, _ScratchIncidents(), _NoWindows(), _NoAudit())
    correlator.ingest([Alert(tenant_id=ctx.tenant_id, rule_id=a.rule_id, resource_id=a.resource_id or "unknown",
                             severity=a.severity, title=a.title, observed_at=window.end)
                       for a in alerts if a.status == "active"])
    metrics = correlator.metrics().model_dump(mode="json")
    if metrics["volume"] == 0:
        return {"status": "no_data", "observability_status": result.observability_status}
    return {"status": "ok", **metrics, "observability_status": result.observability_status}
# -- on-call, standing approvals, handovers -----------------------------------------------------------------------
@router.put("/oncall/schedules")
def put_oncall_schedules(items: Items, ctx: TenantContext = Depends(require(Permission.admin)),
                         repo=Depends(get_repository),
                         sre: InMemorySreRepository = Depends(get_sre_repository)) -> list[dict[str, Any]]:
    schedules = _parse_items(ctx, items, OnCallSchedule)
    table = sre.for_tenant(ctx).oncall_schedules
    try:
        keep = {s.id for s in schedules if s.id}
        for existing in table.list():
            if existing.id not in keep:
                table.delete(existing.id)
        saved = [table.create(s) for s in schedules]
    except PermissionError:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant_suspended") from None
    TenantAuditSink(repo.for_tenant(ctx)).append("oncall_schedules.updated", "oncall_schedule", ctx.tenant_id,
                                                 {"ids": sorted(s.id for s in saved)})
    return [s.model_dump(mode="json") for s in saved]
@router.post("/standing-approvals", status_code=status.HTTP_201_CREATED)
def post_standing_approval(body: Annotated[dict[str, Any], Body()],
                           ctx: TenantContext = Depends(require(Permission.approve)), repo=Depends(get_repository),
                           sre: InMemorySreRepository = Depends(get_sre_repository),
                           profiles: RepositoryProfileLookup = Depends(get_profile_lookup),
                           clock: Callable[[], datetime] = Depends(get_clock)) -> dict[str, Any]:
    check_body_tenant(ctx, body.get("tenant_id"))
    try:
        request = StandingApprovalRequest.model_validate({k: v for k, v in body.items() if k != "tenant_id"})
    except ValidationError as exc:
        raise _unprocessable(exc) from None
    try:
        approval = create_standing_approval(ctx, request, profiles, sre.for_tenant(ctx).standing_approvals,
                                            TenantAuditSink(repo.for_tenant(ctx)), clock())
    except StandingApprovalProhibited as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
            "code": exc.code, "message": "The environment's governance profile does not allow standing approvals"}
        ) from None
    except PermissionError:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="insufficient_role") from None
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return approval.model_dump(mode="json")
@router.get("/nightshift/handovers")
def list_handovers(ctx: TenantContext = Depends(require(Permission.read)),
                   sre: InMemorySreRepository = Depends(get_sre_repository)) -> list[dict[str, Any]]:
    return [r.model_dump(mode="json") for r in sre.for_tenant(ctx).handover_reports.list()]
