---
name: add-dataobs-monitor
description: Add a default or tenant-specific DataObs monitor (alert rule) to the monitor catalog monitors/default.yaml with correct tenant scoping. Use when adding health, lag, failure or SLO monitors under src/dpe_obs/ or the DataObs integration.
---

# Add a DataObs monitor

Owned paths: `src/dpe_obs/`, `monitors/`, `ansible/roles/otel/`. DataObs requires Elasticsearch and Kibana 9.6 or later.

## Tenant scoping rules
- Data lives in indices `dataobs-{tenant_id}-*`. Tenant ids are UUIDs, never user-controlled strings in index names.
- Telemetry carries resource attributes `dpe.tenant`, `dpe.project`, `dpe.environment`, `dpe.component`.
- A monitor must filter on `dpe.tenant = {{tenant_id}}` and target only `dataobs-{{tenant_id}}-*`. It is rendered once per tenant into that tenant's Kibana space. No monitor may span tenants.
- The Observability Gateway never exposes raw Elasticsearch queries; monitors are rendered from the catalog by DPE, not supplied by users as queries.

## Steps

1. **Pick the signal.** Identify the metric or log field, the component type (`dpe.component`) and the condition. Check the collector config (`otel-config.yml.j2`) emits that signal; if not, extend the template first.
2. **Add the entry** to `monitors/default.yaml`:
   ```yaml
   - id: kafka-consumer-lag
     title: Kafka consumer lag high
     component: streaming
     index: "dataobs-{{tenant_id}}-metrics-*"
     filter:
       - term: { dpe.tenant: "{{tenant_id}}" }
       - term: { dpe.component: streaming }
     condition: { metric: kafka.consumer.lag, aggregation: max, operator: ">", threshold: 10000, window: 5m }
     severity: high
     notify: dpe_incident_webhook
     runbook: lag-high
   ```
   Keep ids unique and stable. Existing catalog monitors: Kafka consumer lag, database health, search cluster health, job failures.
3. **Rendering.** Ensure the renderer substitutes `tenant_id` from the `TenantContext`/render context and fails if the placeholder is missing or the rendered rule lacks the tenant filter.
4. **Delivery.** Default monitors are applied per tenant on first deploy through the Kibana alerting API in the tenant's space. The action posts to `POST /v1/hooks/dataobs/incidents`, signed with HMAC using the tenant's secret reference; the webhook resolves the tenant from registration and creates an `Incident`.
5. **Tenant overrides.** Tenant rules may tighten thresholds. They are stored per tenant and rendered with the same tenant filter. Do not allow a tenant override to remove the filter.
6. **Health handling.** Gateway calls use timeouts and a circuit breaker; a failure returns `observability_status=degraded` and must not break the deployment flow. No data or only stale data means `unknown`, never `healthy`.
7. **Tests:**
   - Unit: each catalog entry validates against the monitor schema and has a unique id.
   - Property (Hypothesis): for any tenant id and any catalog monitor, the rendered rule contains the tenant filter for that tenant and an index pattern that matches only `dataobs-{tenant}-*`.
   - Unit: webhook with invalid signature returns 401 and writes a security audit event.
8. **Docs.** List the monitor in `docs/runbook.md` with its remediation.

## Checklist before opening a PR
- Tenant filter and index pattern present in the rendered output.
- Collector emits the signal.
- Catalog schema test and tenant-scoping property test pass.
