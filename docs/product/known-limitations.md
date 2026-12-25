# Known limitations of v0.1.0-pilot
This page restates the limits in [../release/0.1.0-pilot.md](../release/0.1.0-pilot.md) in the terms of a user, and adds the
limits of the routes that the application serves. The code is the source of truth. The full list of
differences from the original spec is in
[../architecture/known-differences-from-spec.md](../architecture/known-differences-from-spec.md).

## Validation
- No real cloud account has been used. AWS shows **Preview** until you complete the
  [validation checklist](../pilot/validation-checklist.md) in a sandbox account. Never use production.
- Azure and GCP are validated against mocks only. VMware, IBM Cloud and Oracle Cloud have no adapter.
- Snowflake and ServiceNow are tested against fake clients only.
- Bundled Elasticsearch and Kibana ran against the real 9.6.0 images in docker-compose only. Kubernetes and systemd are not
  validated on a real cluster or host.

## Features that are served with limits
- Monitor, Delivery, SRE and the agents API are served by the control plane. Without a configured Elasticsearch endpoint the
  Monitor and Delivery reads answer `degraded` and the console shows "no data". Nothing is invented.
- There are no list routes for standing approvals and on-call schedules, so those two cards in the SRE page cannot load. The
  create form for a standing approval sends only environment ids, and the API also requires resource types and runbook ids.
- Data quality, lineage and pipelines arrive with DataObs. On the Elasticsearch backend the quality and lineage routes answer
  `409 capability_unavailable`, and the console shows "arrives with DataObs".
- SLO, alert rule and anomaly job writes to Kibana are tested against a fake HTTP server only, not a live Kibana 9.6. A failed write shows as `sync_failed` and the worker retries it. Cases are not built yet.
  Those writes answer `503 observability_unavailable`.
- Night_Shift runs in the scheduled worker when `DPE_NIGHTSHIFT_ENABLED` is true and the tenant enables it. No runbook
  executor ships with this release, so a queued runbook job fails with `runbook_executor_unavailable` and the incident
  stays open for a person. Escalations use the notification channels subscribed to `incident.opened`. A triage
  reservation left by a crashed process is not retried. A standing approval use spent before a failed enqueue is not
  refunded.
- Drift detection is not scheduled and its findings are not exposed. When it is wired, it records findings and never applies.
- Legacy unversioned routes (for example `/projects`) remain for the default tenant with `Deprecation` headers. Use `/v1`.
## Credentials and accounts
- Role assumption (`aws_assume_role`) is built. The default `json_env` mode needs a credential you refresh before each
  plan, apply and destroy. Federated issuers are not built. Sessions last at most one hour.
- One job uses one role in one account. Single region.
- Only the `tenant_account` state backend on AWS can run. `tfc_workspace` has no client. `platform_managed` is for development
  or a PoC tenant.
- `aws-secretsmanager` references resolve in the worker, and names must be under `dpe/tenants/<tenant_id>/`. `env` references work only
  with `DPE_DEV_MODE=true`.

## Components
- AWS search and observability are self-managed only. Streaming, RDS, object storage and compute are managed only.
- Settings are limited to those the adapter allows. Networking is private unless you set a public flag and policies pass.
- Promotion compares Blueprint content, and environment-specific overrides such as sizing are not supported yet.

## Observability
- With the Elasticsearch backend, data quality, lineage, pipelines, SLO and anomaly capabilities are off.
- Bundled cluster: one node, no high availability, 30-day trial license started only when you set `DPE_ELASTIC_START_TRIAL`.
  After it ends alerting, SLO and anomaly detection are off.
- `DPE_OBSERVABILITY_BACKEND=dataobs` is a valid value, but the DataObs transport is not wired in the API.

## Identity
- Nothing provisions a platform user at the first OIDC sign-in, so the tenant switcher shows the active tenant only for such users.
- The sign-in rate limit per address, the TOTP replay guard and signing-key caches are per API process. With several API
  replicas the address limit multiplies by the replica count.
- Sign-in delays are counted per API process and are forgotten after 15 quiet minutes. A revoked session can still be
  accepted for up to 30 seconds (`DPE_AUTH_SESSION_CACHE_SECONDS`).
- Behind a proxy, `DPE_TRUSTED_PROXIES` must list it. Without it, all clients share the proxy's address for rate limiting.

## Evidence and governance
- Evidence bundles are stored in platform storage with row-level security. Writing to your own account and per-tenant
  encryption are not built.
- A newer Blueprint version created after a plan is not detected by `can_apply`. The run applies the planned Blueprint.

## Operations
- Back up only the PostgreSQL database and the Terraform state. There is no upgrade path beyond forward-only migrations.
- Windows hosts are not supported for the worker.
- The move from the earlier MIT license to a proprietary license should be confirmed by counsel before a public release.

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
