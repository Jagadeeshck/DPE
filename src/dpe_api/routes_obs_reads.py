"""``GET /v1/observability/{resources,health,metrics,logs,traces,streams,quality,lineage}``.

Every read goes through the observability gateway, which builds the tenant filter from the ``TenantContext`` only.
Caller input (resource, metric, time range) becomes structured ``FieldFilter`` values under ``must``. A degraded or
unsupported backend returns that status with ``data: null``, never zeros or a healthy state. ``resources`` is read
from the tenant's registered resources.
"""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Callable
from fastapi import APIRouter, Depends, HTTPException, Query as QueryParam, status
from pydantic import StringConstraints
from dpe.tenancy import TenantContext
from dpe_api.guards import Permission, require
from dpe_api.dependencies import get_repository
from dpe_api.obs_dependencies import get_clock, get_obs_gateway
from dpe_api.routes_observability import get_license_status, get_version_status
from dpe_obs.backend import elasticsearch_mode, observability_backend, status_document
from dpe_obs.license import LicenseStatus
from dpe_obs.models import FieldFilter, GatewayResult, Query, TimeRange
from dpe_obs.version import VersionStatus
router = APIRouter(prefix="/v1")
DEFAULT_WINDOW = timedelta(hours=1)
MAX_RESOURCE_IDS = 100
Ident = Annotated[str, StringConstraints(min_length=1, max_length=256)]
def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
def time_range(clock: Callable[[], datetime], start: datetime | None, end: datetime | None,
               default: timedelta = DEFAULT_WINDOW) -> TimeRange:
    """Default is the last ``default`` ending now. 422 when the end is before the start."""
    end = _utc(end) if end is not None else clock()
    start = _utc(start) if start is not None else end - default
    if end < start:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"code": "invalid_time_range", "message": "'to' must not be before 'from'"})
    return TimeRange(start=start, end=end)
def gateway_body(result: GatewayResult[Any], is_empty: Callable[[Any], bool] | None = None) -> dict[str, Any]:
    """The contract ``GatewayResult`` body. An ok result without data carries ``no_data: true``."""
    body = result.model_dump(mode="json")
    if result.observability_status == "ok" and (result.data is None or (is_empty is not None and is_empty(result.data))):
        body["no_data"] = True
    return body
def _capability_unavailable(name: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
        "code": "capability_unavailable", "capability": name, "reason": "arrives with DataObs",
        "message": f"{name} arrives with DataObs"})
def require_capability(name: str, versions: VersionStatus, license: LicenseStatus | None) -> None:
    """409 when the configured backend cannot serve ``name``. Version or connection problems are not a missing
    capability: they pass through so the gateway reports ``unsupported_version`` or ``degraded``. Fails closed: when
    the status cannot be computed (for example an invalid backend setting) the answer is 503
    ``observability_status_unavailable``, never data."""
    try:
        document = status_document(observability_backend(), versions, license, elasticsearch_mode())
    except Exception:  # noqa: BLE001 - whatever the reason, no data is served without a computed status
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail={
            "code": "observability_status_unavailable",
            "message": "The observability status could not be computed"}) from None
    if versions.status == "ok" and not document["capabilities"].get(name, False):
        raise _capability_unavailable(name)
def _filters(**fields: Any) -> list[FieldFilter]:
    """Only non-empty caller values become filters, always through ``FieldFilter`` (never raw DSL)."""
    out: list[FieldFilter] = []
    for field, value in fields.items():
        values = value if isinstance(value, list) else ([value] if value else [])
        if values:
            out.append(FieldFilter(field=field, values=list(values)))
    return out
Resource = Annotated[str | None, QueryParam(min_length=1, max_length=256)]
From = Annotated[datetime | None, QueryParam(alias="from")]
To = Annotated[datetime | None, QueryParam(alias="to")]
@router.get("/observability/resources")
def list_observed_resources(environment_id: Annotated[str | None, QueryParam(max_length=128)] = None,
                            ctx: TenantContext = Depends(require(Permission.read)),
                            repo=Depends(get_repository)) -> dict[str, Any]:
    resources = repo.for_tenant(ctx).platform_resources.list()
    items = [{"id": r.id, "name": r.name, "component_type": r.component_type, "provider_id": r.provider_id,
              "external_id": r.external_id, "environment_id": r.environment_id, "managed": r.managed,
              "state": r.state}
             for r in resources if r.state == "active" and (environment_id is None or r.environment_id == environment_id)]
    return gateway_body(GatewayResult(data=items, observability_status="ok"), lambda d: not d)
@router.get("/observability/health")
def get_health(resource_id: Annotated[list[Ident] | None, QueryParam(max_length=MAX_RESOURCE_IDS)] = None,
               start: From = None, end: To = None, ctx: TenantContext = Depends(require(Permission.read)),
               gateway: Any = Depends(get_obs_gateway), clock: Callable[[], datetime] = Depends(get_clock)
               ) -> dict[str, Any]:
    result = gateway.health(ctx, list(resource_id or []), time_range(clock, start, end))
    return gateway_body(result, lambda d: not d)
@router.get("/observability/metrics")
def get_metrics(resource_id: Annotated[str, QueryParam(min_length=1, max_length=256)],
                metric: Annotated[str, QueryParam(min_length=1, max_length=256)],
                start: From = None, end: To = None, ctx: TenantContext = Depends(require(Permission.read)),
                gateway: Any = Depends(get_obs_gateway), clock: Callable[[], datetime] = Depends(get_clock)
                ) -> dict[str, Any]:
    query = Query(filters=_filters(**{"dpe.resource_id": resource_id, "metric": metric}),
                  time_range=time_range(clock, start, end), size=1000)
    return gateway_body(gateway.metrics(ctx, query), lambda d: not d.points)
@router.get("/observability/logs")
def get_logs(resource_id: Annotated[str, QueryParam(min_length=1, max_length=256)], start: From = None,
             end: To = None, ctx: TenantContext = Depends(require(Permission.read)),
             gateway: Any = Depends(get_obs_gateway), clock: Callable[[], datetime] = Depends(get_clock)
             ) -> dict[str, Any]:
    query = Query(filters=_filters(**{"dpe.resource_id": resource_id}), time_range=time_range(clock, start, end))
    return gateway_body(gateway.logs(ctx, query), lambda d: not d.items)
@router.get("/observability/traces")
def get_traces(resource_id: Resource = None, start: From = None, end: To = None,
               ctx: TenantContext = Depends(require(Permission.read)), gateway: Any = Depends(get_obs_gateway),
               clock: Callable[[], datetime] = Depends(get_clock)) -> dict[str, Any]:
    query = Query(filters=_filters(**{"dpe.resource_id": resource_id}), time_range=time_range(clock, start, end))
    return gateway_body(gateway.traces(ctx, query), lambda d: not d.items)
@router.get("/observability/streams")
def get_streams(resource_id: Resource = None, start: From = None, end: To = None,
                ctx: TenantContext = Depends(require(Permission.read)), gateway: Any = Depends(get_obs_gateway),
                clock: Callable[[], datetime] = Depends(get_clock)) -> dict[str, Any]:
    query = Query(filters=_filters(**{"dpe.resource_id": resource_id}), time_range=time_range(clock, start, end))
    return gateway_body(gateway.streams(ctx, query), lambda d: not d.streams)
@router.get("/observability/quality")
def get_quality(resource_id: Resource = None, start: From = None, end: To = None,
                ctx: TenantContext = Depends(require(Permission.read)), gateway: Any = Depends(get_obs_gateway),
                clock: Callable[[], datetime] = Depends(get_clock),
                versions: VersionStatus = Depends(get_version_status),
                license: LicenseStatus | None = Depends(get_license_status)) -> dict[str, Any]:
    require_capability("quality", versions, license)
    query = Query(filters=_filters(**{"dpe.resource_id": resource_id}), time_range=time_range(clock, start, end))
    return gateway_body(gateway.quality(ctx, query), lambda d: not d.checks)
@router.get("/observability/lineage")
def get_lineage(resource_id: Resource = None, ctx: TenantContext = Depends(require(Permission.read)),
                gateway: Any = Depends(get_obs_gateway), versions: VersionStatus = Depends(get_version_status),
                license: LicenseStatus | None = Depends(get_license_status)) -> dict[str, Any]:
    require_capability("lineage", versions, license)
    query = Query(filters=_filters(**{"dpe.resource_id": resource_id}))
    return gateway_body(gateway.lineage(ctx, query), lambda d: not d.edges)
