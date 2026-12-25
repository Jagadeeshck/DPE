# Observability Gateway Contract

- **Version:** 1.5.0
- **Producer:** WS7 (`src/dpe_obs/`)
- **Consumers:** WS1 (API routes, incident intake), WS8 (agents, read only), WS9 (through REST), WS11 (connector telemetry)
- **Requirements:** 11, 12, 13, 20, 16.7

## Interface

```python
class HealthStatus(BaseModel):
    state: Literal["healthy", "degraded", "unhealthy", "unknown"]
    evidence: list[Evidence]     # source, observed_at, metric, value

class ObservabilityGateway(Protocol):
    def health(self, ctx: TenantContext, resource_ids: list[str], range: TimeRange) -> GatewayResult[list[HealthStatus]]: ...
    def metrics(self, ctx: TenantContext, query: MetricQuery) -> GatewayResult[MetricSeries]: ...
    def logs(self, ctx: TenantContext, query: LogQuery) -> GatewayResult[LogPage]: ...
    def traces(self, ctx: TenantContext, query: TraceQuery) -> GatewayResult[TracePage]: ...
    def lineage(self, ctx: TenantContext, query: LineageQuery) -> GatewayResult[LineageGraph]: ...
    def quality(self, ctx: TenantContext, query: QualityQuery) -> GatewayResult[QualityReport]: ...
    def streams(self, ctx: TenantContext, query: StreamQuery) -> GatewayResult[StreamReport]: ...
    def incidents(self, ctx: TenantContext, query: IncidentQuery) -> GatewayResult[list[Incident]]: ...

class GatewayResult(BaseModel, Generic[T]):
    data: T | None
    observability_status: Literal["ok", "degraded", "unsupported_version"]

def derive_health(observations: list[Observation], now: datetime, staleness: timedelta) -> HealthStatus: ...
```

Related pure functions owned by WS7: `compute_dora(events, range)`, `correlate(incident, events, window)`.

SRE surface (same tenant rules): SLOs, alert rules, anomaly detection jobs, Cases, Alert_Zero metrics, on-call schedules, runbooks. Their Python protocols are added as minor versions.

Incident intake: signed webhook `POST /v1/hooks/dataobs/incidents`. Signature is HMAC over the body with a per-tenant secret reference. The tenant is resolved from the DataObs registration, never from the body.

## Invariants

1. Every method takes a `TenantContext`.
2. Every Elasticsearch query is wrapped in a `bool` query whose `filter` contains `term: dpe.tenant = ctx.tenant_id` and targets only index patterns `dataobs-{tenant}-*`. Caller filters go under `must`. A caller filter can never remove or override the tenant filter.
3. Raw Elasticsearch or Kibana query pass-through is never exposed. The browser has no direct access to DataObs.
4. Alert rules, anomaly jobs, SLOs, Cases and results are scoped to one tenant (Kibana space and role mapping per tenant; dedicated deployment in dedicated mode).
5. `derive_health` returns `unknown` when there are no observations or only stale ones. It never returns `healthy` without fresh evidence. `evidence` lists source, observation time and metric.
6. Gateway calls use timeouts and a circuit breaker. On failure they return `observability_status=degraded` and never raise into the deployment flow.
7. Elasticsearch or Kibana older than 9.6 yields `unsupported_version`, and SRE features that depend on 9.6 are disabled.
8. `compute_dora` returns `no_data`, not zeros, when there are no events in range.
9. Invalid webhook signature returns 401 and writes a security audit event. No incident is created.
10. Telemetry written by DPE carries `dpe.tenant`, `dpe.project`, `dpe.environment`, `dpe.component`.
11. Query text and error messages pass through the `Redactor` before leaving the gateway.

## Change rules

See `README.md` common rules. Additionally:

- A new gateway method or new optional query field is minor.
- Any change to the tenant filter construction is major and needs a security review plus a new isolation test.
- The `GatewayResult` shape is shared with the REST API. A change here requires a matching `rest-api-v1.yaml` change in the same PR set.

## Backends (since 1.1.0)
`DPE_OBSERVABILITY_BACKEND` is `elasticsearch` (default, pilot) or `dataobs`. Both use the same gateway, the same `dataobs-{tenant}-*` indices and the same 9.6 version gate; DataObs writes to the indices the pilot already created.
- `elasticsearch`: the collector exports straight to Elasticsearch 9.6 data streams `dataobs-{tenant}-{logs,metrics,traces}-default`, keeps the `dpe.*` resource attributes and reads its API key from an environment variable named in config (the key is behind a tenant-scoped SecretRef, never rendered). Data quality, lineage and pipelines are not available (`capabilities.quality`, `lineage`, `pipelines` are false).
- Tenant setup (`ElasticsearchBackend.setup_tenant`, idempotent): one index template per kind with `dpe.tenant` as `constant_keyword`, the three data streams, the Kibana space `dpe-{tenant}`, `dpe-{tenant}-reader` (document filter on `dpe.tenant`, read in the tenant space only) and `dpe-{tenant}-writer`, and a role mapping for the group `dpe-{tenant}`. Each is recorded as a Platform_Resource (`component_type` observability, `provider_id` elasticsearch). A suspended tenant is refused.
- Incident source, "signal, then verify by pull": `ElasticsearchBackend.ensure_incident_rule` creates the Kibana alert rule in the tenant space (tags: the tenant id, `severity:<s>`, optional `resource:<id>` and `environment:<id>`) and a webhook connector that posts only `{"rule_id": "<tenant>-<rule>"}` to `POST /v1/hooks/kibana/alerts` over https, on fire and on recovery. Headers: `X-DPE-Registration` (the tenant's DataObs registration id) and `X-DPE-Token`, the secret behind that registration's SecretRef, held in the connector's encrypted `secrets.secretHeaders` and never in config, rules or Platform_Resources. DPE compares the token in constant time; an unknown registration, unresolvable secret or wrong token gives the same 401, and a wrong token audits `security.webhook_signature_invalid` once per registration and 5-minute window. Valid signals are limited to 120 per registration and window (429). A rule id without the tenant prefix gives 422 before any read.
- On a valid signal DPE trusts nothing in the body except the rule id. It pulls the rule's alerts with `dpe_obs.alerts.KibanaAlertSource` from `.alerts-observability.threshold.alerts-*`, filtered on `kibana.space_ids = dpe-{tenant}`, `kibana.alert.rule.tags = {tenant}` and the rule id, behind the 9.6 gate and a circuit breaker, and re-checks the space, tag and rule prefix on every returned document. Each active alert becomes an incident with `source_ref = kibana:<kibana.alert.uuid>` (unique per tenant, migration 0008), so one rule can raise many incidents and a replayed or forged signal only causes a re-check. A recovered alert appends `incident.alert_recovered` once and runs the clearance check. A degraded source answers 202 `{"status": "degraded"}` and creates nothing.
- Catch-up: the scheduled worker pulls every active tenant's alerts every `DPE_ALERT_POLL_SECONDS` (default 300, minimum 30) when an alert source is wired, so a lost signal does not lose an incident. The DataObs path `POST /v1/hooks/dataobs/incidents` (HMAC-signed incident body) is unchanged for later.
- `ObservabilityBackend` protocol: `register_resources(ctx, project_id, environment, resources) -> RegistrationResult`. `DataObsRegistrationClient` and `ElasticsearchBackend` implement it.
- Wiring (since 1.3.0): `dpe_obs.backend.build_backend` picks `ElasticsearchBackend` or `DataObsRegistrationClient` from the setting. `dpe_obs.es_http` holds the HTTP adapters (`HttpElasticsearch`, `HttpKibana`): one fixed call per protocol method, no generic request, API key read from the variable named by `DPE_ELASTICSEARCH_API_KEY_ENV`, no redirects, no response body in errors. `DPE_ELASTICSEARCH_URL` and `DPE_KIBANA_URL` must be https unless `DPE_DEV_MODE=true`; otherwise the status route reports `degraded` and nothing is sent. The API (`get_alert_source`) and the scheduled worker (`build_scheduled_tasks`) build a `KibanaAlertSource` from the environment when the backend is `elasticsearch`. `python -m dpe_obs.setup_cli --tenant-id <id>` runs `setup_tenant`. Not yet wired (follow-up): calling `register_resources` or `setup_tenant` automatically after an apply, and a CLI for `ensure_incident_rule`.
- Status: `GET /v1/observability/status` returns `{backend, version, status, capabilities, mode, pilot_only, license, capability_reasons, reason}` (REST API 1.10.0). `mode` is `DPE_ELASTICSEARCH_MODE` (`external` default, `bundled` ships Elasticsearch and Kibana with DPE for the pilot). `alerting`, `slo` and `anomaly` need the 9.6 gate and an active trial, platinum or enterprise license (`dpe_obs.license`).

## Change log

- 1.0.0: initial version.
- 1.1.0 (additive): Elasticsearch-direct backend, `DPE_OBSERVABILITY_BACKEND`, `ObservabilityBackend` protocol, tenant setup and Kibana alert-rule incident source, status document.
- 1.2.0 (additive): the Kibana incident source is "signal, then verify by pull" (`POST /v1/hooks/kibana/alerts`, `KibanaAlertSource`, one incident per Kibana alert, catch-up poll). It replaces the 1.1.0 fixed signed body per rule, which was never released.
- 1.3.0 (additive): HTTP adapters, `build_backend`, https requirement for the Elasticsearch and Kibana URLs, alert source wiring in the API and the scheduled worker, `dpe_obs.setup_cli`.
- 1.4.0 (additive): `DPE_ELASTICSEARCH_MODE`, `DPE_ELASTICSEARCH_CA_BUNDLE`, `DPE_ELASTICSEARCH_API_KEY_FILE`, license detection and license-aware capabilities in the status document, a separate Kibana signal token (`DPE_KIBANA_SIGNAL_SECRET_*`), `dpe_obs.post_apply` (registers resources and creates the default rules after a successful apply), `dpe_obs.license_cli`, `setup_cli --rules`. The collector renderer requires https for the Elasticsearch endpoint unless `DPE_DEV_MODE=true`.
- 1.5.0 (additive): SRE desired-state sync. `PUT /v1/slos`, `/v1/alert-rules` and `/v1/anomaly-jobs` take the full desired list. DPE stores it, diffs it against the stored records and applies creates, updates and deletes to Kibana in that order (`SreSync`). Each item records `sync_state` (`synced` or `sync_failed`) and `sync_error`, a fixed code (`observability_unavailable`, `version_unsupported`, `invalid_definition`, `sync_error`), never a response body. A Kibana failure keeps the DPE record. An item removed from the list whose delete failed stays with `pending_delete: true` until Kibana deletes it. The scheduled worker retries `sync_failed` items (backoff 30 seconds doubling to 15 minutes) and `pending` items left by a crashed request. `HttpKibana` gains `put_slo`, `delete_slo`, `delete_alert_rule`, `put_ml_job` (job and datafeed, then open and start; an existing job is replaced) and `delete_ml_job`; ML calls go to Elasticsearch `/_ml`. SLO ids longer than 36 characters are replaced by a stable digest because Kibana limits them. Quality and lineage reads return 503 `observability_status_unavailable` when the status cannot be computed. Request bodies follow the Kibana 9.6 APIs but were tested against a fake HTTP server only, not a live Kibana.
