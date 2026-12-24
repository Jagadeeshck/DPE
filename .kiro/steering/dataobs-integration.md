---
inclusion: fileMatch
fileMatchPattern: ["src/dpe_obs/**", "ansible/roles/otel/**"]
---

# DataObs integration

DataObs (https://github.com/Jagadeeshck/DataObs) is the multi-tenant, Elasticsearch-native, OpenTelemetry-based observability product that DPE embeds. Contract: `docs/contracts/observability-gateway.md`.

**Pilot decision (user, Dec 2026):** the pilot uses Elasticsearch and Kibana 9.6 directly as the Observability_Backend. The collector exports straight to Elasticsearch, DPE sets up the tenant's index templates and Kibana space, and Kibana alert rules call the signed DPE incident webhook. DataObs comes later behind the same gateway. **Bundled mode (pilot only):** DPE ships official, pinned Elasticsearch and Kibana 9.6 with an explicitly started Elastic trial license; production uses customer endpoints (`DPE_ELASTICSEARCH_MODE`). Capabilities are license-aware: alerting, SLO and anomaly need an active trial, platinum or enterprise license as well as 9.6, and the status reports the reason when one is off. Keep index patterns `dataobs-{tenant}-*` so DataObs can write to the same indices. Never add a code path that calls DataObs or Elasticsearch from the browser.

## Requirements

- Elasticsearch and Kibana **9.6 or later**. Below 9.6, report observability status `unsupported_version` and disable the dependent SRE features (alerting, ML, SLO, Cases). Do not crash.
- Tenant isolation: Kibana space per tenant, role mappings per tenant, index patterns `dataobs-{tenant}-*` (also `-delivery-*` and `-security-*`). Dedicated mode provisions a separate Elasticsearch and Kibana in the tenant's target.

## Components

- **Collector renderer**: Jinja template producing the OTel collector config. Exporter endpoint, header `X-DataObs-Tenant`, and resource attributes `dpe.tenant`, `dpe.project`, `dpe.environment`, `dpe.component` come from the render context. Extend `ansible/roles/otel/templates/otel-config.yml.j2`.
- **Registration client**: after a successful apply, register each Platform_Resource with its identifiers.
- **Observability_Gateway**: every method takes a `TenantContext`. Wrap each request in a `bool` query with `filter: term dpe.tenant = ctx.tenant_id` and target only that tenant's index patterns. Caller filters go under `must`. No raw query pass-through. Timeouts and a circuit breaker. On failure return `observability_status=degraded` and never fail a Deployment_Run.
- **Health derivation**: pure `derive_health(observations, now, staleness)` returning `healthy | degraded | unhealthy | unknown` plus evidence (source, observation time, metric). No or stale observations give `unknown`, never healthy.
- **Default monitors**: `monitors/default.yaml` covers Kafka consumer lag, database health, search cluster health, job failures. Applied per tenant on first deploy.
- **Incident intake**: signed webhook (HMAC, per-tenant secret reference) maps the DataObs tenant to the DPE tenant. Invalid signature gives 401 and a security audit event.
- **Run telemetry**: emit OTel spans and metrics on each Deployment_Run state transition.
- **Delivery and SRE**: `compute_dora` returns `no_data`, not zeros, when there are no events. Alert grouping fingerprints (rule id, resource id, symptom key). Night_Shift runbooks run only under an unexpired Standing_Approval and through the worker, not an agent.

## Do not

- Expose Elasticsearch to the browser or build queries from unvalidated user strings.
- Put secrets in collector configs. Use secret references.
