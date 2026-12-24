# ADR 0003: Elasticsearch-direct observability now, DataObs later

- **Status:** Accepted for v0.1.0-pilot
- **Deciders:** DPE architecture, KJC InfoTech Limited

## Context

The product vision is DataObs: a multi-tenant, Elasticsearch-native observability product with data quality, lineage and
pipeline views. DataObs is not ready for the first pilot. The pilot still needs per-tenant health, logs, alerts and
incidents in the console.

## Decision

For v0.1.0-pilot, DPE uses Elasticsearch and Kibana 9.6 or later directly through the same Observability Gateway that
DataObs will use later. `DPE_OBSERVABILITY_BACKEND` is `elasticsearch` (default) or `dataobs`.

- Tenant data lives in `dataobs-{tenant}-*` indices, with one Kibana space per tenant and roles with a tenant document
  filter. The index naming is the same one DataObs will write to.
- `GET /v1/observability/status` reports the backend, the version and which capabilities exist. With the Elasticsearch
  backend `quality`, `lineage` and `pipelines` are false, and the console hides those views.
- 9.6 is the minimum because alerting, SLO and anomaly detection features need it. Older versions report
  `unsupported_version`.
- The pilot can bundle a single-node Elasticsearch and Kibana with a 30-day trial license in all three install modes.
  Production uses customer-supplied endpoints.

## Consequences

- The pilot ships without waiting for DataObs, and switching later is a gateway backend change, not a console rewrite.
- Alerting, SLO and anomaly detection depend on a trial or paid Elastic license. After the bundled trial ends they turn
  off.
- The browser never calls Elasticsearch. Every query is built by `dpe_obs.query` with a fixed tenant filter.

See [deployment.md](../deployment.md#elasticsearch-and-kibana-bundled-or-external) and the
[observability gateway contract](../../contracts/observability-gateway.md).

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
