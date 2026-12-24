"""Elasticsearch-direct observability backend for the pilot (requirements 9.11 to 9.13).

``ElasticsearchBackend`` sets up one tenant on Elasticsearch and Kibana 9.6: index templates and data streams for
``dataobs-{tenant}-*``, the tenant's Kibana space, roles with a tenant document filter, a role mapping, and Kibana
alert rules that open DPE incidents through the signed incident webhook. Every call is idempotent and every name and
body is built here from the ``TenantContext``. The two client protocols have one explicit method per operation; there
is no generic request method.
"""
from __future__ import annotations
import json
import logging
import re
from typing import Any, Callable, Protocol
from dpe.secrets import AWS_TENANT_PREFIX, SecretResolver, name_in_tenant_namespace
from dpe.tenancy import TenantContext
from dpe_obs.query import KINDS, index_pattern, kibana_space_id, safe_tenant_id, tenant_filter
from dpe_obs.redact import redact_text
from dpe_obs.registration import RegistrationResult, ResourceRegistration
from dpe_obs.sre.management import AlertRuleSpec, SreManager
from dpe_store.models import SecretRef
logger = logging.getLogger(__name__)
PROVIDER_ID = "elasticsearch"
COMPONENT_TYPE = "observability"
DATA_STREAM_KINDS = ("metrics", "logs", "traces")
WEBHOOK_PATH = "/v1/hooks/dataobs/incidents"
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_TITLE_RE = re.compile(r"^[^{}\x00-\x1f\x7f]{1,200}\Z")
_URL_RE = re.compile(r"^https?://[^\s\"'{}]+\Z")
class ElasticsearchAdmin(Protocol):
    """The slice of the Elasticsearch API that tenant setup uses. Tests supply a fake."""
    def put_index_template(self, name: str, body: dict[str, Any]) -> None:
        """Create or replace a composable index template."""
    def ensure_data_stream(self, name: str) -> None:
        """Create the data stream. Must do nothing when it already exists."""
    def put_role(self, name: str, body: dict[str, Any]) -> None:
        """Create or replace a role."""
    def put_role_mapping(self, name: str, body: dict[str, Any]) -> None:
        """Create or replace a role mapping."""
class KibanaSetupApi(Protocol):
    """The slice of the Kibana API that tenant setup uses. Tests supply a fake."""
    def ensure_space(self, space_id: str, body: dict[str, Any]) -> None:
        """Create or update the space."""
    def put_webhook_connector(self, space_id: str, connector_id: str, body: dict[str, Any]) -> None:
        """Create or replace a webhook connector in the space."""
    def put_alert_rule(self, space_id: str, rule_id: str, body: dict[str, Any]) -> None:
        """Create or replace an alert rule in the space."""
class PlatformResourceSink(Protocol):
    def register(self, component_type: str, provider_id: str, external_id: str, name: str,
                 environment_id: str | None = None) -> Any: ...
def check_secret_ref_scope(ref: SecretRef, tenant_id: str) -> None:
    """A SecretRef given to the Elasticsearch backend must be scoped to the tenant and, for AWS Secrets Manager,
    must name a secret under ``dpe/tenants/<tenant>/`` (the same rule as the API)."""
    if ref.scope != tenant_id:
        raise ValueError("secret reference is scoped to another tenant")
    if ref.backend == "aws-secretsmanager" and not name_in_tenant_namespace(ref.name, AWS_TENANT_PREFIX, tenant_id):
        raise ValueError("secret name must be under dpe/tenants/<tenant>/")
def _check_tenant_ctx(ctx: TenantContext) -> str:
    if ctx.is_suspended:
        raise PermissionError("suspended tenants are read-only")
    return safe_tenant_id(ctx.tenant_id)
def role_names(ctx: TenantContext) -> tuple[str, str]:
    tenant = safe_tenant_id(ctx.tenant_id)
    return f"dpe-{tenant}-reader", f"dpe-{tenant}-writer"
def index_template_body(ctx: TenantContext, kind: str) -> dict[str, Any]:
    """Template for ``dataobs-{tenant}-{kind}-*``. ``dpe.tenant`` is a constant keyword, so a document that carries
    another tenant's id is rejected by Elasticsearch itself."""
    tenant = safe_tenant_id(ctx.tenant_id)
    body: dict[str, Any] = {
        "index_patterns": [index_pattern(ctx, kind)],
        "priority": 200,
        "_meta": {"managed_by": "dpe", "dpe.tenant": tenant},
        "template": {"mappings": {"properties": {
            "@timestamp": {"type": "date"},
            "dpe.tenant": {"type": "constant_keyword", "value": tenant},
            "dpe.project": {"type": "keyword"},
            "dpe.environment": {"type": "keyword"},
            "dpe.component": {"type": "keyword"},
            "dpe.resource_id": {"type": "keyword"},
        }}},
    }
    if kind in DATA_STREAM_KINDS:
        body["data_stream"] = {}
    return body
def reader_role_body(ctx: TenantContext) -> dict[str, Any]:
    tenant = safe_tenant_id(ctx.tenant_id)
    return {
        "indices": [{"names": [index_pattern(ctx)], "privileges": ["read", "view_index_metadata"],
                     "query": json.dumps(tenant_filter(ctx), sort_keys=True)}],
        "applications": [{"application": "kibana-.kibana", "privileges": ["read"],
                          "resources": [f"space:{kibana_space_id(ctx)}"]}],
        "metadata": {"managed_by": "dpe", "dpe.tenant": tenant},
    }
def writer_role_body(ctx: TenantContext) -> dict[str, Any]:
    return {
        "indices": [{"names": [index_pattern(ctx)], "privileges": ["create_doc", "create_index", "auto_configure"]}],
        "metadata": {"managed_by": "dpe", "dpe.tenant": safe_tenant_id(ctx.tenant_id)},
    }
def role_mapping_body(ctx: TenantContext) -> dict[str, Any]:
    tenant = safe_tenant_id(ctx.tenant_id)
    return {"roles": [role_names(ctx)[0]], "enabled": True, "rules": {"field": {"groups": f"dpe-{tenant}"}},
            "metadata": {"managed_by": "dpe", "dpe.tenant": tenant}}
def space_body(ctx: TenantContext) -> dict[str, Any]:
    space = kibana_space_id(ctx)
    return {"id": space, "name": space, "description": "DPE observability space",
            "disabledFeatures": []}
def incident_payload(ctx: TenantContext, spec: AlertRuleSpec, environment_id: str | None = None) -> dict[str, Any]:
    """Map an alert rule to the incident body the DPE webhook expects. No tenant id is sent: the tenant comes from
    the webhook registration."""
    tenant = safe_tenant_id(ctx.tenant_id)
    if not _TITLE_RE.match(spec.name):
        raise ValueError("alert rule name cannot be used as an incident title")
    if environment_id is not None and not _ID_RE.match(environment_id):
        raise ValueError("invalid environment id")
    payload: dict[str, Any] = {"incident_id": f"es-{tenant}-{spec.id}", "title": spec.name,
                               "severity": spec.severity}
    if spec.resource_id:
        payload["resource_id"] = spec.resource_id
    if environment_id:
        payload["environment_id"] = environment_id
    return payload
def _canonical(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))
class ElasticsearchBackend:
    """Implements ``ObservabilityBackend`` for the direct Elasticsearch backend."""
    def __init__(self, es: ElasticsearchAdmin, kibana: KibanaSetupApi,
                 resources_for: Callable[[TenantContext], PlatformResourceSink],
                 sign: Callable[[bytes, bytes], str] | None = None) -> None:
        from dpe_api.incidents.signature import sign as default_sign
        self._es = es
        self._kibana = kibana
        self._resources_for = resources_for
        self._sign = sign or default_sign
    # -- tenant setup -----------------------------------------------------------------------------------------
    def setup_tenant(self, ctx: TenantContext, environment_id: str | None = None) -> list[str]:
        """Create or update the tenant's templates, data streams, space, roles and role mapping. Returns the
        external ids recorded as Platform_Resources. Safe to run again."""
        tenant = _check_tenant_ctx(ctx)
        space = kibana_space_id(ctx)
        reader, writer = role_names(ctx)
        sink = self._resources_for(ctx)
        recorded: list[str] = []
        def record(kind: str, name: str) -> None:
            external_id = f"{kind}/{name}"
            sink.register(COMPONENT_TYPE, PROVIDER_ID, external_id, name, environment_id)
            recorded.append(external_id)
        for kind in KINDS:
            name = f"dataobs-{tenant}-{kind}"
            self._es.put_index_template(name, index_template_body(ctx, kind))
            record("index_template", name)
        for kind in DATA_STREAM_KINDS:
            name = f"dataobs-{tenant}-{kind}-default"
            self._es.ensure_data_stream(name)
            record("data_stream", name)
        self._kibana.ensure_space(space, space_body(ctx))
        record("kibana_space", space)
        self._es.put_role(reader, reader_role_body(ctx))
        record("role", reader)
        self._es.put_role(writer, writer_role_body(ctx))
        record("role", writer)
        self._es.put_role_mapping(reader, role_mapping_body(ctx))
        record("role_mapping", reader)
        return recorded
    def register_resources(self, ctx: TenantContext, project_id: str, environment: str,
                           resources: list[ResourceRegistration]) -> RegistrationResult:
        """After a successful apply: make sure the tenant is set up. Telemetry carries ``dpe.resource_id``, so no
        per-resource remote call is needed. Failures never fail the run."""
        try:
            self.setup_tenant(ctx)
        except Exception as exc:  # noqa: BLE001 - observability setup is best effort after apply
            logger.warning("Elasticsearch tenant setup failed (%s): %s", type(exc).__name__, redact_text(str(exc)))
            return RegistrationResult(failed=[r.resource_id for r in resources])
        return RegistrationResult(registered=[r.resource_id for r in resources])
    # -- incident source --------------------------------------------------------------------------------------
    def ensure_incident_rule(self, ctx: TenantContext, spec: AlertRuleSpec, dpe_base_url: str, registration_id: str,
                             secret_ref: SecretRef, resolver: SecretResolver,
                             environment_id: str | None = None) -> str:
        """Create or replace a Kibana alert rule in the tenant's space whose action posts the incident body to the
        signed DPE webhook. The HMAC key is resolved here, for this call only, with the tenant's context. The body
        is fixed per rule, so it is signed once and only the signature goes into the connector. Because the body is
        fixed, a rule maps to one ``incident_id``; repeated firings return the existing incident."""
        tenant = _check_tenant_ctx(ctx)
        if not _URL_RE.match(dpe_base_url or ""):
            raise ValueError("invalid DPE base URL")
        if not _ID_RE.match(registration_id or ""):
            raise ValueError("invalid registration id")
        check_secret_ref_scope(secret_ref, tenant)
        body = _canonical(incident_payload(ctx, spec, environment_id))
        key = resolver.resolve(secret_ref, tenant).reveal().encode()
        signature = self._sign(key, body.encode())
        space = kibana_space_id(ctx)
        rule_id = SreManager._scoped_id(ctx, spec.id)
        connector_id = f"{rule_id}-webhook"[:128]
        self._kibana.put_webhook_connector(space, connector_id, {
            "name": f"dpe-incident-{spec.id}", "connector_type_id": ".webhook",
            "config": {"url": dpe_base_url.rstrip("/") + WEBHOOK_PATH, "method": "post", "hasAuth": False,
                       "headers": {"Content-Type": "application/json", "X-DPE-Registration": registration_id,
                                   "X-DPE-Signature": signature}},
            "secrets": {},
        })
        rule = SreManager._rule_body(ctx, rule_id, spec)
        rule["actions"] = [{"group": "custom_threshold.fired", "id": connector_id, "params": {"body": body},
                            "frequency": {"summary": False, "notify_when": "onActionGroupChange"}}]
        self._kibana.put_alert_rule(space, rule_id, rule)
        sink = self._resources_for(ctx)
        sink.register(COMPONENT_TYPE, PROVIDER_ID, f"kibana_connector/{connector_id}", connector_id, environment_id)
        sink.register(COMPONENT_TYPE, PROVIDER_ID, f"kibana_rule/{rule_id}", rule_id, environment_id)
        return rule_id
