"""Version-gated Kibana and Elasticsearch management for SRE features (requirements 20.1, 20.4, 20.15, 20.16).

``KibanaApi`` has one explicit method per operation. There is no generic request method and no raw query input:
every body is built here from structured input, carries the ``dpe.tenant`` term filter and the tenant's
``dataobs-{tenant}-*`` index, and goes to the tenant's Kibana space.
"""

from __future__ import annotations
import hashlib
import logging
import re
from typing import Any, Callable, Literal, Protocol
from pydantic import BaseModel, Field
from dpe.secrets import Redactor
from dpe.tenancy import Role, TenantContext
from dpe_obs.gateway import CircuitBreaker
from dpe_obs.models import GatewayResult, ObservabilityStatus
from dpe_obs.query import index_pattern, kibana_space_id, safe_tenant_id, tenant_filter
from dpe_obs.sre.models import Slo
from dpe_obs.version import VersionStatus

logger = logging.getLogger(__name__)
_REDACTOR = Redactor()
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}\Z")
_WRITE_ROLES = (Role.builder, Role.approver, Role.admin)
MAX_KIBANA_SLO_ID = 36  # the Kibana SLO API accepts ids of 8 to 36 characters


class KibanaApi(Protocol):
    """The slice of Kibana and Elasticsearch that SRE management uses. Tests supply a fake."""

    def put_alert_rule(self, space_id: str, rule_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Create or replace an alert rule in the space."""

    def put_ml_job(self, space_id: str, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Create an anomaly detection job and its datafeed."""

    def put_slo(self, space_id: str, slo_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Create or replace an SLO."""

    def delete_alert_rule(self, space_id: str, rule_id: str) -> dict[str, Any]:
        """Delete an alert rule. A rule that does not exist is not an error."""
    def delete_ml_job(self, space_id: str, job_id: str) -> dict[str, Any]:
        """Delete an anomaly detection job and its datafeed. A job that does not exist is not an error."""
    def delete_slo(self, space_id: str, slo_id: str) -> dict[str, Any]:
        """Delete an SLO. An SLO that does not exist is not an error."""
    def create_case(self, space_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Open a case."""


class AlertRuleSpec(BaseModel):
    id: str
    name: str
    metric: str = Field(min_length=1, max_length=128)
    aggregation: Literal["max", "min", "avg", "sum"] = "max"
    operator: Literal[">", ">=", "<", "<="] = ">"
    threshold: float
    window: str = Field(default="5m", pattern=r"^\d{1,3}[mhd]\z")
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    resource_id: str | None = None


class AnomalyJobSpec(BaseModel):
    id: str
    metric: str = Field(min_length=1, max_length=128)
    function: Literal["mean", "max", "min", "sum", "high_mean"] = "mean"
    bucket_span: str = Field(default="15m", pattern=r"^\d{1,3}[mhd]\z")
    resource_id: str | None = None


class CaseSpec(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4000)
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    incident_id: str | None = None


def _valid_id(value: str) -> str:
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise ValueError("id must be lower-case letters, digits, '-' or '_' (1 to 64 characters)")
    return value


def _must(resource_id: str | None) -> list[dict[str, Any]]:
    return [{"term": {"dpe.resource_id": resource_id}}] if resource_id else []


class SreManager:
    def __init__(
        self, client: KibanaApi, version_status: Callable[[], VersionStatus], breaker: CircuitBreaker | None = None
    ) -> None:
        self._client = client
        self._version_status = version_status
        self._breaker = breaker or CircuitBreaker()

    # -- operations -------------------------------------------------------------------------------------------
    def upsert_alert_rule(self, ctx: TenantContext, spec: AlertRuleSpec) -> GatewayResult[dict[str, Any]]:
        rule_id = self._scoped_id(ctx, spec.id)
        body = self._rule_body(ctx, rule_id, spec)
        return self._call(ctx, ("alerting",), lambda space: self._client.put_alert_rule(space, rule_id, body), rule_id)

    def create_anomaly_job(self, ctx: TenantContext, spec: AnomalyJobSpec) -> GatewayResult[dict[str, Any]]:
        job_id = self._scoped_id(ctx, spec.id)
        query = {"bool": {"filter": [tenant_filter(ctx)], "must": _must(spec.resource_id)}}
        body = {
            "job_id": job_id,
            "groups": [safe_tenant_id(ctx.tenant_id)],
            "analysis_config": {
                "bucket_span": spec.bucket_span,
                "detectors": [{"function": spec.function, "field_name": "value", "partition_field_name": "metric"}],
                "influencers": ["dpe.resource_id"],
            },
            "data_description": {"time_field": "@timestamp"},
            "datafeed_config": {
                "datafeed_id": f"datafeed-{job_id}",
                "indices": [index_pattern(ctx, "metrics")],
                "query": {
                    "bool": {
                        "filter": [*query["bool"]["filter"], {"term": {"metric": spec.metric}}],
                        "must": query["bool"]["must"],
                    }
                },
            },
        }
        return self._call(ctx, ("ml",), lambda space: self._client.put_ml_job(space, job_id, body), job_id)

    def upsert_slo(self, ctx: TenantContext, slo: Slo) -> GatewayResult[dict[str, Any]]:
        """Create or update the SLO and its burn-rate alert rule."""
        slo_id = self._scoped_id(ctx, slo.id)
        kibana_slo_id = self._kibana_slo_id(slo_id)
        tenant = safe_tenant_id(ctx.tenant_id)
        count = lambda field: {"metrics": [{"name": "A", "aggregation": "sum", "field": field}], "equation": "A"}  # noqa: E731
        slo_body = {
            "id": kibana_slo_id,
            "name": f"{slo.id}: {slo.indicator}"[:128],
            "description": f"DPE SLO {slo.id} of tenant {tenant}",
            "objective": {"target": slo.target},
            "timeWindow": {"duration": slo.window, "type": "rolling"},
            "budgetingMethod": "occurrences",
            "indicator": {
                "type": "sli.metric.custom",
                "params": {
                    "index": index_pattern(ctx, "slo"),
                    "filter": {"kqlQuery": "", "filters": [{"meta": {}, **query_filter} for query_filter in (
                        {"query": tenant_filter(ctx)}, *({"query": f} for f in _must(slo.resource_id)))]},
                    "good": count("slo.good"),
                    "total": count("slo.total"),
                    "timestampField": "@timestamp",
                },
            },
            "tags": ["dpe", tenant],
        }
        rule_id = f"{tenant}-slo-burn-{_valid_id(slo.id)}"[:128]
        rule_body = {
            "id": rule_id,
            "name": f"SLO burn rate: {slo.id}",
            "rule_type_id": "slo.rules.burnRate",
            "consumer": "slo",
            "schedule": {"interval": "1m"},
            "actions": [],
            "tags": ["dpe", tenant],
            "params": {
                "sloId": kibana_slo_id,
                "windows": [{
                    "id": "dpe-burn",
                    "burnRateThreshold": slo.burn_threshold,
                    "maxBurnRateThreshold": max(slo.burn_threshold, round(1 / (1 - slo.target), 3)),
                    "longWindow": {"value": 1, "unit": "h"},
                    "shortWindow": {"value": 5, "unit": "m"},
                    "actionGroup": "slo.burnRate.alert",
                }],
            },
        }
        def op(space: str) -> dict[str, Any]:
            created = self._client.put_slo(space, kibana_slo_id, slo_body)
            self._client.put_alert_rule(space, rule_id, rule_body)
            return created
        return self._call(ctx, ("slo", "alerting"), op, slo_id)
    def delete_alert_rule(self, ctx: TenantContext, raw_id: str) -> GatewayResult[dict[str, Any]]:
        rule_id = self._scoped_id(ctx, raw_id)
        return self._call(ctx, ("alerting",), lambda space: self._client.delete_alert_rule(space, rule_id), rule_id)
    def delete_anomaly_job(self, ctx: TenantContext, raw_id: str) -> GatewayResult[dict[str, Any]]:
        job_id = self._scoped_id(ctx, raw_id)
        return self._call(ctx, ("ml",), lambda space: self._client.delete_ml_job(space, job_id), job_id)
    def delete_slo(self, ctx: TenantContext, raw_id: str) -> GatewayResult[dict[str, Any]]:
        """Delete the SLO and its burn-rate rule."""
        slo_id = self._scoped_id(ctx, raw_id)
        rule_id = f"{safe_tenant_id(ctx.tenant_id)}-slo-burn-{_valid_id(raw_id)}"[:128]
        def op(space: str) -> dict[str, Any]:
            self._client.delete_alert_rule(space, rule_id)
            return self._client.delete_slo(space, self._kibana_slo_id(slo_id))
        return self._call(ctx, ("slo", "alerting"), op, slo_id)
    def open_case(self, ctx: TenantContext, spec: CaseSpec) -> GatewayResult[dict[str, Any]]:
        tenant = safe_tenant_id(ctx.tenant_id)
        body = {
            "title": spec.title,
            "description": spec.description,
            "severity": spec.severity,
            "owner": "observability",
            "tags": ["dpe", tenant, *([f"incident:{spec.incident_id}"] if spec.incident_id else [])],
            "connector": {"id": "none", "name": "none", "type": ".none", "fields": None},
            "settings": {"syncAlerts": False},
            "customFields": [],
        }
        return self._call(ctx, ("cases",), lambda space: self._client.create_case(space, body), None)

    # -- helpers ----------------------------------------------------------------------------------------------
    @staticmethod
    def _scoped_id(ctx: TenantContext, raw_id: str) -> str:
        return f"{safe_tenant_id(ctx.tenant_id)}-{_valid_id(raw_id)}"[:128]

    @staticmethod
    def _kibana_slo_id(scoped_id: str) -> str:
        """The scoped id when Kibana accepts it, else a stable digest of it (still one id per tenant and SLO)."""
        if len(scoped_id) <= MAX_KIBANA_SLO_ID:
            return scoped_id
        return "dpe-" + hashlib.sha256(scoped_id.encode()).hexdigest()[: MAX_KIBANA_SLO_ID - 4]
    @staticmethod
    def _rule_body(ctx: TenantContext, rule_id: str, spec: AlertRuleSpec) -> dict[str, Any]:
        tenant = safe_tenant_id(ctx.tenant_id)
        return {
            "id": rule_id,
            "name": spec.name,
            "rule_type_id": "observability.rules.custom_threshold",
            "consumer": "alerts",
            "schedule": {"interval": "1m"},
            "actions": [],
            "tags": ["dpe", tenant, f"severity:{spec.severity}"],
            "params": {
                "index": index_pattern(ctx, "metrics"),
                "query": {
                    "bool": {
                        "filter": [tenant_filter(ctx), {"term": {"metric": spec.metric}}],
                        "must": _must(spec.resource_id),
                    }
                },
                "criteria": [
                    {
                        "aggregation": spec.aggregation,
                        "field": "value",
                        "comparator": spec.operator,
                        "threshold": [spec.threshold],
                        "timeSize": spec.window[:-1],
                        "timeUnit": spec.window[-1],
                    }
                ],
            },
        }

    def _call(
        self,
        ctx: TenantContext,
        features: tuple[str, ...],
        op: Callable[[str], dict[str, Any]],
        resource_id: str | None,
    ) -> GatewayResult[dict[str, Any]]:
        if ctx.is_suspended:
            raise PermissionError("suspended tenants are read-only")
        if ctx.role not in _WRITE_ROLES:
            raise PermissionError("role cannot change observability settings")
        status = self._version_status()
        if not all(status.feature_enabled(f) for f in features):
            gated: ObservabilityStatus = "degraded" if status.status == "degraded" else "unsupported_version"
            return GatewayResult(data=None, observability_status=gated)
        if not self._breaker.allow():
            return GatewayResult(data=None, observability_status="degraded")
        space = kibana_space_id(ctx)
        try:
            response = op(space)
        except Exception as exc:  # noqa: BLE001 - a backend failure must never reach the caller's flow
            self._breaker.record_failure()
            logger.warning("sre management call failed (%s): %s", type(exc).__name__, _REDACTOR.scrub_text(str(exc)))
            return GatewayResult(data=None, observability_status="degraded")
        self._breaker.record_success()
        data: dict[str, Any] = {"space": space, "response": response if isinstance(response, dict) else {}}
        if resource_id is not None:
            data["id"] = resource_id
        return GatewayResult(data=data, observability_status="ok")
