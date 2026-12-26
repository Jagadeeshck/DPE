# Known differences from the spec

The product spec lives in `.kiro/specs/dpe-multitenant-platform/` (requirements, design, tasks). The architecture and
product documentation describe the code on `poc` at commit `a868603`. Where the code differs from the spec, this page
records the difference. Nothing here changes an acceptance criterion; a difference is closed when the code catches up
or the spec is amended.

Status: **Gap** means the spec asks for it and the code does not do it yet. **Changed** means the code made a
different choice on purpose.

## Contract and routes
`docs/contracts/rest-api-v1.yaml` and the application serve the same operations. `tests/contract/test_contract_conformance.py`
fails when one side has an operation the other lacks. The legacy unversioned routes (for example `/projects`,
`/blueprints/validate`, `/health`) are also served for the default tenant, with `Deprecation` and `Sunset` headers, backed by
an in-memory store. The spec replaced them with `/v1`.

## Observability, SRE, delivery and agents routes
Served by the control plane. SRE records (SLOs, alert rules, anomaly jobs, on-call schedules, standing approvals, handovers)
are in memory until the PostgreSQL tables and a migration exist. Quality and lineage arrive with DataObs and answer
`409 capability_unavailable` on the Elasticsearch backend. The seven deterministic agents run through
`POST /v1/agents/{type}` and `POST /v1/agents/workflow`.

## Drift detection is not scheduled

Spec (requirements on governance, design "Route to live"): drift detection runs on a schedule per environment, records
findings and opens an incident for production drift.
Code: `DriftService` in `dpe_api/governance/drift.py` implements the cron-based due check, a refresh-only plan, findings
and the production incident, and has no apply path. Nothing calls it. The scheduled worker does not run it, no route
exposes findings, and the console's drift page requests a drift findings path that is neither in the contract nor
served. Status: Gap.

## State backend strategies

Spec: three strategies behind one interface, `tenant_account` (default), `tfc_workspace` and `platform_managed`.
Code: all three classes exist in `dpe_state`. The worker builds backends with an AWS storage client only, so
`tenant_account` on AWS is the one strategy that can run. The others raise "no client is configured". Status: Gap for
`tfc_workspace`. `platform_managed` is restricted to development mode or a PoC tenant by design.

## Agents

Spec (design, "Agent layer"): seven deterministic agents, plus an agent API, an LLM abstraction and incident agents.
Code: the seven deterministic agents, the LLM abstraction with redaction and fallback, the registry, `AgentService`, and
the `incident_analysis` and `remediation` agents exist. The two incident agents are reachable through
`POST /v1/incidents/{id}/analyze` and `POST /v1/incidents/{id}/remediations`. The seven deterministic agents are also
exposed through `POST /v1/agents/{type}`. Agents never apply in either place.

## Observability

Spec (original): DataObs, multi-tenant on Elasticsearch, is the backend and powers data quality, lineage and pipelines.
Code: Changed for the pilot. Elasticsearch and Kibana 9.6 are used directly (`DPE_OBSERVABILITY_BACKEND=elasticsearch`).
With that backend `quality`, `lineage` and `pipelines` are false in `GET /v1/observability/status`, and the console
hides the DataObs views. `dataobs` is a valid setting, and `POST /v1/hooks/dataobs/incidents` is served, but the DataObs
transport is not wired in the API. See [ADR 0003](decisions/0003-elasticsearch-direct-observability.md).

## Authentication

Spec (original design): OIDC bearer tokens with group claims mapped to roles, and static tokens.
Code: Changed. Authentication realms replace the per-tenant OIDC settings: an ordered realm chain per tenant (native,
oidc, jwt, API token), role-mapping rules, DPE-signed tokens and a platform chain. Existing tenant `oidc_issuer`,
`oidc_audience` and `idp_group_roles` settings are copied into an `oidc-migrated` realm and rules by migrations 0009 and
0010. See [ADR 0004](decisions/0004-authentication-realms.md).
Gap: memberships (the tenant switcher) list only users that exist in the platform `users` table. Nothing provisions a
user at the first OIDC sign-in, so an unprovisioned OIDC user sees the active tenant only.

## Python version

Spec (design): Python 3.10 or later. Code and packaging: `requires-python = ">=3.11"`. Ubuntu 22.04 ships 3.10 and is not
supported. See [ADR 0009](decisions/0009-python-3-11-floor.md).

## Secrets

Spec: secret backends are the cloud secret managers, plus `value_from_env` in development mode.
Code: adds the `platform-file` backend for secrets that DPE itself provisions (the Kibana signal token) and for hosts with
no cloud secret manager. It is not used for cloud credentials. See
[ADR 0008](decisions/0008-platform-file-secret-backend.md). The `local-file` backend does the same for the sign-in
signing key and TOTP seeds, which DPE writes itself.

## Credentials for cloud accounts

Spec: role assumption or federated credentials.
Code: role assumption is built (`auth_mode` `aws_assume_role`). The default `json_env` mode takes a JSON object of
environment variables that the user refreshes before each run. Federated issuers are not built. Sessions last at most one
hour. Status: Gap, listed in the release notes.

## Providers

Spec: provider order AWS, Azure, GCP, VMware, IBM Cloud, Oracle Cloud.
Code: adapters exist for AWS, Azure and GCP only. All report `validated: false` today. VMware, IBM Cloud and Oracle Cloud
have no adapter. The order is unchanged; see [ADR 0006](decisions/0006-cloud-order.md).

## Install modes

Spec: three install modes. Code: all three exist. The Helm template for the scheduled worker, listed as outstanding in
the task notes, now exists (`helm/dpe/templates/workers.yaml`). The bundled Elasticsearch and Kibana path ran against the
real 9.6.0 images only in docker-compose. Kubernetes and systemd are not validated on a real cluster or host.

## Shared in-process state

The sign-in rate limit per address, the TOTP replay guard and the signing key caches live in each API process. With
several API replicas, the address limit is multiplied by the replica count and a TOTP code could be replayed once on
another replica inside its window. The per-account failure counter and lockout are in PostgreSQL. This is a deliberate
choice recorded in the design document ("Authentication realms: security decisions").

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
