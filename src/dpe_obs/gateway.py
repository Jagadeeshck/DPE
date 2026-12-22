"""Observability gateway: the only path from DPE to DataObs data (docs/contracts/observability-gateway.md)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Protocol, TypeVar

from pydantic import ValidationError
from dpe.tenancy import TenantContext
from dpe_obs.delivery.models import DeliveryEvent, SecurityFinding
from dpe_obs.health import derive_health
from dpe_obs.models import (
    GatewayResult, HealthStatus, Incident, LineageGraph, LogPage, MetricSeries, Observation, QualityReport,
    Query, SloCounts, StreamReport, TENANT_FIELD, TimeRange, TracePage, FieldFilter,
)
from dpe_obs.query import build_search
from dpe_obs.redact import redact_text
from dpe_obs.version import VersionStatus

logger = logging.getLogger(__name__)
T = TypeVar("T")

DEFAULT_TIMEOUT_SECONDS = 5.0
DEFAULT_STALENESS = timedelta(minutes=5)


class SearchClient(Protocol):
    """The slice of the Elasticsearch client the gateway uses. Tests supply a fake."""

    def search(self, *, index: str, body: dict[str, Any], request_timeout: float) -> dict[str, Any]: ...


class CircuitBreaker:
    """Opens after ``failure_threshold`` consecutive failures, then allows one trial after ``reset_seconds``."""

    def __init__(self, failure_threshold: int = 3, reset_seconds: float = 30.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._threshold = failure_threshold
        self._reset = reset_seconds
        self._clock = clock
        self._failures = 0
        self._opened_at: float | None = None
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            if self._opened_at is None:
                return True
            if self._clock() - self._opened_at >= self._reset:
                self._opened_at = self._clock()  # half-open: one trial window
                return True
            return False

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_at = None

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self._threshold:
                self._opened_at = self._clock()

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._opened_at is not None


def _get(source: dict[str, Any], dotted: str) -> Any:
    if dotted in source:
        return source[dotted]
    node: Any = source
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class ElasticsearchGateway:
    """Implements the ``ObservabilityGateway`` protocol on Elasticsearch 9.6 or later."""

    def __init__(self, client: SearchClient, version_status: Callable[[], VersionStatus],
                 breaker: CircuitBreaker | None = None, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
                 staleness: timedelta = DEFAULT_STALENESS,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self._client = client
        self._version_status = version_status
        self._breaker = breaker or CircuitBreaker()
        self._timeout = timeout_seconds
        self._staleness = staleness
        self._clock = clock

    def version_status(self) -> VersionStatus:
        return self._version_status()

    # -- core -------------------------------------------------------------------------------------------------
    def _hits(self, ctx: TenantContext, kind: str, query: Query | None) -> list[dict[str, Any]] | str:
        """Return tenant-verified ``_source`` documents, or a status string (``degraded``/``unsupported_version``)."""
        if self._version_status().status == "unsupported_version":
            return "unsupported_version"
        request = build_search(ctx, kind, query)
        if not self._breaker.allow():
            return "degraded"
        try:
            response = self._client.search(index=request["index"], body=request["body"], request_timeout=self._timeout)
            hits = response["hits"]["hits"]
            sources = [h["_source"] for h in hits if isinstance(h.get("_source"), dict)]
        except Exception as exc:  # noqa: BLE001 - a backend failure must never reach the deployment flow
            self._breaker.record_failure()
            logger.warning("observability query failed (%s): %s", type(exc).__name__, redact_text(str(exc)))
            return "degraded"
        self._breaker.record_success()
        # Defense in depth: drop any document that is not stamped with this tenant.
        return [s for s in sources if _get(s, TENANT_FIELD) == ctx.tenant_id]

    def _run(self, ctx: TenantContext, kind: str, query: Query | None,
             build: Callable[[list[dict[str, Any]]], T]) -> GatewayResult[T]:
        hits = self._hits(ctx, kind, query)
        if isinstance(hits, str):
            return GatewayResult(data=None, observability_status=hits)
        return GatewayResult(data=build(hits), observability_status="ok")

    # -- protocol ---------------------------------------------------------------------------------------------
    def health(self, ctx: TenantContext, resource_ids: list[str],
               range: TimeRange) -> GatewayResult[list[HealthStatus]]:
        query = Query(
            filters=[FieldFilter(field="dpe.resource_id", values=list(resource_ids))] if resource_ids else [],
            time_range=range, size=1000,
        )
        if not resource_ids:
            return GatewayResult(data=[], observability_status="ok")
        now = self._clock()

        def build(docs: list[dict[str, Any]]) -> list[HealthStatus]:
            grouped: dict[str, list[Observation]] = {rid: [] for rid in resource_ids}
            for doc in docs:
                rid = _get(doc, "dpe.resource_id")
                observed = _parse_time(doc.get("@timestamp"))
                if rid not in grouped or observed is None:
                    continue
                level = _get(doc, "level")
                grouped[rid].append(Observation(
                    source=str(_get(doc, "dpe.component") or "dataobs"), metric=str(_get(doc, "metric") or "unknown"),
                    observed_at=observed, value=_get(doc, "value"),
                    level=level if level in ("ok", "warn", "critical") else "ok",
                ))
            result = []
            for rid, observations in grouped.items():
                status = derive_health(observations, now, self._staleness)
                result.append(status.model_copy(update={"resource_id": rid}))
            return result

        return self._run(ctx, "metrics", query, build)

    def metrics(self, ctx: TenantContext, query: Query) -> GatewayResult[MetricSeries]:
        return self._run(ctx, "metrics", query, lambda docs: MetricSeries(points=docs))

    def logs(self, ctx: TenantContext, query: Query) -> GatewayResult[LogPage]:
        return self._run(ctx, "logs", query, lambda docs: LogPage(items=docs))

    def traces(self, ctx: TenantContext, query: Query) -> GatewayResult[TracePage]:
        return self._run(ctx, "traces", query, lambda docs: TracePage(items=docs))

    def lineage(self, ctx: TenantContext, query: Query) -> GatewayResult[LineageGraph]:
        return self._run(ctx, "lineage", query, lambda docs: LineageGraph(edges=docs))

    def quality(self, ctx: TenantContext, query: Query) -> GatewayResult[QualityReport]:
        return self._run(ctx, "quality", query, lambda docs: QualityReport(checks=docs))

    def streams(self, ctx: TenantContext, query: Query) -> GatewayResult[StreamReport]:
        return self._run(ctx, "streams", query, lambda docs: StreamReport(streams=docs))

    def incidents(self, ctx: TenantContext, query: Query) -> GatewayResult[list[Incident]]:
        def build(docs: list[dict[str, Any]]) -> list[Incident]:
            return [Incident(
                id=_get(d, "incident.id"), title=_get(d, "incident.title"), severity=_get(d, "incident.severity"),
                status=_get(d, "incident.status"), resource_id=_get(d, "dpe.resource_id"),
                opened_at=_parse_time(d.get("@timestamp")),
            ) for d in docs]

        return self._run(ctx, "incidents", query, build)

    # -- delivery, DevSecOps and SLO data ---------------------------------------------------------------------
    def delivery_events(self, ctx: TenantContext, query: Query) -> GatewayResult[list[DeliveryEvent]]:
        def build(docs: list[dict[str, Any]]) -> list[DeliveryEvent]:
            return _parse_documents(docs, DeliveryEvent.from_document)
        return self._run(ctx, "delivery", query, build)

    def security_findings(self, ctx: TenantContext, query: Query) -> GatewayResult[list[SecurityFinding]]:
        def build(docs: list[dict[str, Any]]) -> list[SecurityFinding]:
            return _parse_documents(docs, SecurityFinding.from_document)
        return self._run(ctx, "security", query, build)

    def slo_counts(self, ctx: TenantContext, slo_id: str, range: TimeRange) -> GatewayResult[SloCounts]:
        status = self._version_status()
        if not status.feature_enabled("slo"):
            return GatewayResult(data=None, observability_status=status.status if status.status != "ok" else "degraded")
        query = Query(filters=[FieldFilter(field="slo.id", values=[slo_id])], time_range=range, size=1000)

        def build(docs: list[dict[str, Any]]) -> SloCounts:
            good = total = 0
            for doc in docs:
                g, t = _get(doc, "slo.good"), _get(doc, "slo.total")
                if isinstance(g, int) and isinstance(t, int) and not isinstance(g, bool) and 0 <= g <= t:
                    good, total = good + g, total + t
            return SloCounts(slo_id=slo_id, good=good, total=total)
        return self._run(ctx, "slo", query, build)


def _parse_documents(docs: list[dict[str, Any]], parse: Callable[[dict[str, Any]], T]) -> list[T]:
    """Skip malformed documents instead of failing the whole read."""
    parsed: list[T] = []
    for doc in docs:
        try:
            parsed.append(parse(doc))
        except (ValueError, ValidationError, TypeError):
            continue
    return parsed
