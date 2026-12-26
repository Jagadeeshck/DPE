# Components

One section per package. "Owner" is the workstream that owns the paths (see `.kiro/steering/structure.md`). Interfaces
are versioned in [docs/contracts/](../contracts/README.md); the contract is the normative description, so this page
links to it instead of repeating signatures.

| Package or path | Owner | Contract |
|---|---|---|
| [`src/dpe`](#srcdpe-deploy-engine) | WS3 (`runner.py`), shared base | [tenancy](../contracts/tenancy.md) |
| [`src/dpe_api`](#srcdpe_api-control-plane-api) | WS1 | [REST API v1](../contracts/rest-api-v1.yaml), [tenancy](../contracts/tenancy.md), [governance](../contracts/governance.md) |
| [`src/dpe_store`](#srcdpe_store-repositories-and-persistence) | WS2 | [repository](../contracts/repository.md) |
| [`src/dpe_worker`](#srcdpe_worker-job-queue-and-workers) | WS3 | [state backend](../contracts/state-backend.md) |
| [`src/dpe_state`](#srcdpe_state-state-backends) | WS3 | [state backend](../contracts/state-backend.md) |
| [`src/dpe_providers`](#srcdpe_providers-provider-adapters) | WS4, WS5, WS6, registry in WS1 | [provider contract](../contracts/provider-contract.md) |
| [`src/dpe_obs`](#srcdpe_obs-observability-gateway-and-sre) | WS7 | [observability gateway](../contracts/observability-gateway.md) |
| [`src/dpe_connectors`](#srcdpe_connectors-external-platform-connectors) | WS11 | [connector contract](../contracts/connector-contract.md) |
| [`src/dpe_agents`](#srcdpe_agents-agents) | WS8 | [agent protocol](../contracts/agent-protocol.md) |
| [`frontend/`](#frontend-console) | WS9 | [REST API v1](../contracts/rest-api-v1.yaml) |
| [`terraform/`](#terraform-ansible-helm-and-deploy) | WS4, WS5, WS6 | [provider contract](../contracts/provider-contract.md) |
| [`helm/dpe`, `deploy/`, `ansible/roles/dpe*`](#terraform-ansible-helm-and-deploy) | WS10, WS7 | none (install guides) |

## `src/dpe`: deploy engine

Responsibility: the original deploy engine (CLI, configuration, tfvars, the Terraform runner, the secret layer) plus
the modules every other package imports without circular imports.

- `dpe.tenancy`: `Role`, `TenantStatus`, `TenantContext`, `ActorType` and the derived-key helpers' types.
- `dpe.secrets`: `SecretRef`, `SecretValue`, `SecretResolver`, the `Redactor` and the secret backends
  (`aws-secretsmanager`, `platform-file`, `local-file`, and `env` for development mode only).
- `dpe.notice`: the single source of the KJC InfoTech copyright line (`notice_markdown()`).
- `dpe.runner`, `dpe.terraform`, `dpe.tfvars`, `dpe.config`: configuration validation and Terraform invocation used
  by the worker.

## `src/dpe_api`: control plane API

Responsibility: the FastAPI application. It authenticates the credential, builds the `TenantContext`, authorizes the
route, calls tenant-bound repositories, appends audit events, evaluates policy and governance, and queues jobs.

| Sub-package | What it does |
|---|---|
| `routes_v1.py`, `routes_connections.py`, `routes_deployments.py`, `routes_state_backends.py`, `routes_observability.py` | Tenants, workspaces, projects, environments, connections, accounts, blueprints, deployments, state backends, providers and observability status |
| `authn.py`, `guards.py`, `dependencies.py` | Authenticators, the `tenant_ctx` dependency, `require(permission)`, suspended-tenant guard, tenant-safe 401/403/404 responses |
| `auth_realms/` | Authentication realms: native accounts (argon2id, TOTP, recovery codes), customer OIDC, JWT service accounts, role-mapping rules, DPE-signed tokens and JWKS, first-start bootstrap, SSRF-safe discovery |
| `auth_cli.py` | Host-side recovery: `python -m dpe_api.auth_cli` (`reset-password`, `reset-mfa`, `retire-key`) |
| `policy_engine.py`, `policy.py`, `blueprints.py` | Policy rules (tenants may only tighten defaults) and Blueprint validation against the Provider_Contract |
| `governance/` | Governance profiles, change windows, freezes, promotion path, the pure governance gate and `can_apply` guard, ServiceNow ticket client and gate, evidence bundles, implementation package, drift service |
| `incidents/` | Incident intake (signed DataObs webhook, Kibana alert signal), analysis, remediation proposals, selection, clearance, day-2 changes, notification channels |
| `access/` | Connector catalog, integrations, access requests, access grants, plugin install |
| `quotas.py` | Per-tenant quotas and usage |
| `health.py` | `GET /healthz` and `GET /readyz`, unauthenticated, no tenant data |
| `telemetry.py` | One OpenTelemetry span and metric sample per request |
| `legacy_deprecation.py`, `app.py`, `store.py` | The unversioned MVP routes still served for the default tenant with `Deprecation` and `Sunset` headers, backed by an in-memory store |

Contract: [rest-api-v1.yaml](../contracts/rest-api-v1.yaml). Not every path in the contract is mounted on `poc`; see
[Known differences from the spec](known-differences-from-spec.md).

## `src/dpe_store`: repositories and persistence

Responsibility: tenant-bound repositories and the PostgreSQL schema behind them. `repository.for_tenant(ctx)` returns
a repository whose every query carries the tenant filter. Two implementations satisfy the same protocols:
`InMemoryRepository` (tests and local mode) and `PostgresRepository`.

- `postgres.py` sets `app.tenant_id` with `set_config(..., true)` (transaction-local) before every tenant query, so
  row-level security is a second layer under the explicit filter.
- `audit_chain.py` computes the per-tenant audit hash chain.
- `migrate.py` and `migrations/` (Alembic, forward-only, files 0001 to 0010) own the schema.

Contract: [repository.md](../contracts/repository.md).

## `src/dpe_worker`: job queue and workers

Responsibility: run work outside the API process.

- `queue_pg.py` (PostgreSQL queue, table `jobs`) and `queue.py` (in-memory queue): enqueue, claim, heartbeat,
  retry with backoff, cancel, recover stale jobs.
- `worker.py`, `__main__.py`: `python -m dpe_worker` is the job worker. It runs `terraform_runner.py` in an isolated
  process (`process.py`) with the environment it is given and its own process group.
- `preflight.py`, `identity.py`, `aws_credentials.py`, `credentials.py`: pre-run checks (state backend active, account
  identity equals the registered account, `account_mismatch` otherwise) and STS AssumeRole into the tenant account,
  one role in one account per job.
- `verification.py`: verifies pending connections, accounts and state backends.
- `scheduled.py`, `scheduled_main.py`: the scheduled worker, `python -m dpe_worker.scheduled_main`.
- `logs.py`: structured run logs, every message passes the Redactor.

Contract: [state-backend.md](../contracts/state-backend.md).

## `src/dpe_state`: state backends

Responsibility: where Terraform state and locks live, and how keys are derived.

- `keys.py`: the state key `tenants/{tenant}/projects/{project}/envs/{environment}` and the working directory
  `/work/{tenant}/{project}/{environment}/{run}`.
- `backends.py`: the `StateBackend` strategies `tenant_account` (default), `tfc_workspace` and `platform_managed`.
- `activation.py`: backend activation, and the rule that `platform_managed` needs development mode or a PoC tenant.
- `aws_storage.py`: the S3 and DynamoDB client for the tenant's own account.
- `bootstrap.py`: per-cloud state bootstrap module references (`terraform/<cloud>/modules/state_bootstrap`).

Contract: [state-backend.md](../contracts/state-backend.md). Which strategies the worker can run today is in
[deployment.md](deployment.md#state-backends).

## `src/dpe_providers`: provider adapters

Responsibility: one `ProviderAdapter` per cloud, a registry, and the conformance suite in `tests/provider_contract/`.
Adapters validate components, render Terraform from `terraform/<provider>/modules`, check connections and supply the
state backend configuration.

- `aws/`: the pilot adapter. `role_arn.py` holds the one role-ARN rule used by both the probe and the run path.
- `azure/`, `gcp/`: preview adapters, validated against mocks only.
- `registry.py`: `GET /v1/providers` reads from it and reports `validated`.

Contract: [provider-contract.md](../contracts/provider-contract.md).

## `src/dpe_obs`: observability gateway and SRE

Responsibility: everything between DPE and Elasticsearch, Kibana or DataObs.

- `backend.py`, `es_backend.py`, `es_http.py`: backend selection (`DPE_OBSERVABILITY_BACKEND`), tenant setup (index
  templates, data streams, Kibana space, roles with a tenant document filter, role mapping), and the status document of
  `GET /v1/observability/status`.
- `query.py`: the tenant-scoped query builder. The tenant term filter is fixed, caller filters go under `must`, and
  there is no raw Elasticsearch pass-through.
- `gateway.py`, `health.py`, `redact.py`: the gateway, health derivation (no fresh evidence means `unknown`) and query
  text redaction.
- `alerts.py`, `signal_token.py`, `post_apply.py`, `monitors.py`: Kibana alert pull, the per-tenant signal token,
  registration and default alert rules after apply, the monitor catalog.
- `license.py`, `version.py`: license detection (alerting, SLO and anomaly detection need a trial or paid license) and
  the 9.6 version gate.
- `setup_cli.py`, `signal_token_cli.py`, `license_cli.py`: `python -m dpe_obs.setup_cli`,
  `python -m dpe_obs.signal_token_cli`, `python -m dpe_obs.license_cli`.
- `delivery/`: CI/CD event normalizers, scanner importers, DORA metrics, signed delivery webhook.
- `sre/`: SLOs, Alert_Zero grouping, on-call, standing approvals, Night_Shift, handover reports.

Contract: [observability-gateway.md](../contracts/observability-gateway.md). The delivery and SRE modules are
served through `routes_delivery.py` and `routes_sre.py` in `dpe_api` (see
[Known differences](known-differences-from-spec.md)).

## `src/dpe_connectors`: external platform connectors

Responsibility: the `Connector` protocol, a registry keyed by platform id, signed plugin manifests, and the Snowflake
connector (one dedicated role per access request, scope-limited, never OWNERSHIP or admin grants). Connector code runs
only in the scheduled worker.

Contract: [connector-contract.md](../contracts/connector-contract.md).

## `src/dpe_agents`: agents

Responsibility: deterministic agents with an LLM abstraction that redacts prompts and replies and falls back on error or
timeout. Agents hold only the permissions `read`, `generate` and `validate`; the registry refuses any other. The
deterministic agents are requirement, architecture, cost, security, iac, validation and ops, coordinated by the
orchestrator. `incident_analysis` and `remediation` are the two agents the API registers today (`AgentService`).
Agents never approve, apply or destroy.

Contract: [agent-protocol.md](../contracts/agent-protocol.md).

## `frontend/`: console

Responsibility: the React 18 and Vite console (TypeScript, Vitest, Testing Library). Navigation entries and the
minimum role that sees them are in `frontend/src/shell/nav.ts`; the server still enforces every permission. Areas:
Home, Build (wizard), Monitor, Delivery, SRE, Incidents, Connectors, Approvals, Governance and Admin. Sign-in shows the
tenant's realms. `VITE_DPE_USE_MOCK=true` runs the console against a mock client.

## `terraform/`, `ansible/`, `helm/` and `deploy/`

- `terraform/{aws,azure,gcp}/modules/<component>` and `terraform/<provider>/blueprint`: the modules the adapters
  render. Every resource carries the tags `dpe_tenant`, `dpe_project` and `dpe_environment`. `terraform/aws/modules/state_bootstrap`
  creates the tenant's state bucket and lock table.
- `helm/dpe`: Kubernetes chart (API, frontend, worker, scheduled worker, migration hook, optional bundled Elasticsearch
  and Kibana).
- `deploy/compose`: single-host docker-compose with the `evaluation` profile (bundled PostgreSQL) and the
  `bundled-elastic` profile (Elasticsearch and Kibana 9.6.0).
- `ansible/roles/dpe` and `ansible/roles/dpe_elastic`: VM install with systemd. `ansible/roles/otel` renders the
  OpenTelemetry collector configuration.

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
