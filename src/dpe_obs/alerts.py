"""Pull Kibana alerts for one tenant (incident source of the Elasticsearch backend, "signal, then verify by pull").

A webhook signal only says "look at rule X". DPE then reads the rule's alerts here, from the Kibana alerts-as-data
indices, with a query built only from the ``TenantContext``: the tenant's Kibana space, the tenant tag that DPE puts
on every rule it creates, and a rule id that must carry the tenant prefix. Each returned document is checked again
against the space and the prefix before it is used.
"""
from __future__ import annotations
import logging
import os
import re
from datetime import datetime
from typing import Any, Callable, Literal, Mapping
from pydantic import BaseModel, Field
from dpe.tenancy import TenantContext
from dpe_obs.gateway import CircuitBreaker, SearchClient, _get
from dpe_obs.backend import observability_backend
from dpe_obs.es_http import build_clients, cached_version_status
from dpe_obs.models import GatewayResult
from dpe_obs.query import kibana_space_id, safe_tenant_id
from dpe_obs.redact import redact_text
from dpe_obs.version import VersionStatus
logger = logging.getLogger(__name__)
ALERTS_INDEX = ".alerts-observability.threshold.alerts-*"
DEFAULT_TIMEOUT_SECONDS = 5.0
MAX_ALERTS = 500
_RULE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}\Z")
_TAG_VALUE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_SEVERITIES = ("low", "medium", "high", "critical")
class KibanaAlert(BaseModel):
    """One alert as read from Elasticsearch. ``uuid`` is the dedupe key (``source_ref`` ``kibana:<uuid>``)."""
    uuid: str = Field(min_length=1, max_length=128)
    rule_id: str
    status: Literal["active", "recovered"]
    title: str = Field(min_length=1, max_length=500)
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    resource_id: str | None = None
    environment_id: str | None = None
def rule_prefix(ctx: TenantContext) -> str:
    return f"{safe_tenant_id(ctx.tenant_id)}-"
def valid_rule_id(ctx: TenantContext, rule_id: str) -> bool:
    """True only for a well-formed rule id that belongs to the tenant (``<tenant>-<name>``)."""
    return isinstance(rule_id, str) and bool(_RULE_ID_RE.match(rule_id)) and rule_id.startswith(rule_prefix(ctx)) \
        and len(rule_id) > len(rule_prefix(ctx))
def build_alert_search(ctx: TenantContext, rule_id: str | None, since: datetime) -> dict[str, Any]:
    """Alerts of the tenant (optionally one rule) that are active, or that changed since ``since``."""
    tenant = safe_tenant_id(ctx.tenant_id)
    if rule_id is not None and not valid_rule_id(ctx, rule_id):
        raise ValueError("rule id does not belong to the tenant")
    filters: list[dict[str, Any]] = [
        {"term": {"kibana.space_ids": kibana_space_id(ctx)}},
        {"term": {"kibana.alert.rule.tags": tenant}},
        {"bool": {"minimum_should_match": 1, "should": [
            {"term": {"kibana.alert.status": "active"}},
            {"range": {"@timestamp": {"gte": since.isoformat()}}},
        ]}},
    ]
    if rule_id is not None:
        filters.append({"term": {"kibana.alert.rule.uuid": rule_id}})
    body = {"size": MAX_ALERTS, "track_total_hits": False,
            "sort": [{"@timestamp": {"order": "desc", "unmapped_type": "date"}}],
            "query": {"bool": {"filter": filters}}}
    return {"index": ALERTS_INDEX, "body": body}
def _tag(tags: list[Any], key: str) -> str | None:
    for tag in tags:
        if isinstance(tag, str) and tag.startswith(key + ":"):
            value = tag[len(key) + 1:]
            return value if _TAG_VALUE_RE.match(value) else None
    return None
def parse_alert(ctx: TenantContext, doc: dict[str, Any], rule_id: str | None) -> KibanaAlert | None:
    """Map an alerts-as-data document to a ``KibanaAlert``. Anything outside the tenant or malformed gives None."""
    spaces = _get(doc, "kibana.space_ids")
    if not isinstance(spaces, list) or kibana_space_id(ctx) not in spaces:
        return None
    doc_rule = _get(doc, "kibana.alert.rule.uuid")
    if not valid_rule_id(ctx, doc_rule) or (rule_id is not None and doc_rule != rule_id):
        return None
    tags = _get(doc, "kibana.alert.rule.tags")
    tags = tags if isinstance(tags, list) else []
    if safe_tenant_id(ctx.tenant_id) not in tags:
        return None
    status = _get(doc, "kibana.alert.status")
    uuid = _get(doc, "kibana.alert.uuid")
    name = _get(doc, "kibana.alert.rule.name")
    if status not in ("active", "recovered") or not isinstance(uuid, str) or not isinstance(name, str):
        return None
    severity = _tag(tags, "severity")
    try:
        return KibanaAlert(uuid=uuid, rule_id=doc_rule, status=status, title=name[:500] or doc_rule,
                           severity=severity if severity in _SEVERITIES else "medium",
                           resource_id=_tag(tags, "resource"), environment_id=_tag(tags, "environment"))
    except ValueError:
        return None
class KibanaAlertSource:
    """Reads alerts through the Elasticsearch search API, behind the 9.6 version gate and a circuit breaker."""
    def __init__(self, client: SearchClient, version_status: Callable[[], VersionStatus],
                 breaker: CircuitBreaker | None = None, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self._client = client
        self._version_status = version_status
        self._breaker = breaker or CircuitBreaker()
        self._timeout = timeout_seconds
    def alerts(self, ctx: TenantContext, rule_id: str | None, since: datetime) -> GatewayResult[list[KibanaAlert]]:
        status = self._version_status()
        if not status.feature_enabled("alerting"):
            gated = "degraded" if status.status == "degraded" else "unsupported_version"
            return GatewayResult(data=None, observability_status=gated)
        request = build_alert_search(ctx, rule_id, since)
        if not self._breaker.allow():
            return GatewayResult(data=None, observability_status="degraded")
        try:
            response = self._client.search(index=request["index"], body=request["body"], request_timeout=self._timeout)
            docs = [h["_source"] for h in response["hits"]["hits"] if isinstance(h.get("_source"), dict)]
        except Exception as exc:  # noqa: BLE001 - a backend failure must never reach the caller's flow
            self._breaker.record_failure()
            logger.warning("alert pull failed (%s): %s", type(exc).__name__, redact_text(str(exc)))
            return GatewayResult(data=None, observability_status="degraded")
        self._breaker.record_success()
        latest: dict[str, KibanaAlert] = {}
        for doc in docs:  # newest first: the first document per uuid wins
            alert = parse_alert(ctx, doc, rule_id)
            if alert is not None and alert.uuid not in latest:
                latest[alert.uuid] = alert
        return GatewayResult(data=list(latest.values()), observability_status="ok")
class DegradedAlertSource:
    """Default until an Elasticsearch client is wired in: never invents alerts."""
    def alerts(self, ctx: TenantContext, rule_id: str | None, since: datetime) -> GatewayResult[list[KibanaAlert]]:
        return GatewayResult(data=None, observability_status="degraded")
def alert_source_from_environment(environ: Mapping[str, str] | None = None) -> KibanaAlertSource | None:
    """A ``KibanaAlertSource`` on the Elasticsearch named by the environment, or ``None`` when the backend is not
    ``elasticsearch`` or the URLs are unset or not https (outside dev mode)."""
    env = environ if environ is not None else os.environ
    if observability_backend(env) != "elasticsearch":
        return None
    clients = build_clients(env)
    return KibanaAlertSource(clients[0], cached_version_status(env)) if clients is not None else None
