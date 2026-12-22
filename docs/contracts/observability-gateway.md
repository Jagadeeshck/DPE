# Observability Gateway Contract

- **Version:** 1.0.0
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

## Change log

- 1.0.0: initial version.
