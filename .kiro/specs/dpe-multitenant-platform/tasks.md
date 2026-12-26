# Implementation Plan: DPE Multi-Tenant Platform

## Overview

Backend, worker, agents and tooling are implemented in Python 3.10+, the frontend in TypeScript/React, and infrastructure in Terraform. Property tests use Hypothesis with at least 100 examples each. Tasks are grouped by workstream so that one Coding Agent can own each group. Each task names its workstream owner in brackets. Tasks marked with `*` are optional tests that can be skipped for a faster first release.

## Tasks

- [ ] 1. Kiro delivery assets, contracts and CI foundation [WS10]
  - [x] 1.1 Create steering files in `.kiro/steering/`
    - Always-included: `product.md`, `tech.md`, `structure.md`, `multitenancy.md`, `security-and-secrets.md`, `testing.md`
    - Conditional: `provider-contract.md`, `dataobs-integration.md`, `frontend.md`, `connectors.md`, `branding.md` (KJC InfoTech identity and license notice rules); manual: `parallel-delivery.md`
    - Capture current-state analysis, tenancy rules, secret rules and the plan, approve, apply sequence
    - _Requirements: 16.4_
  - [x] 1.2 Create Kiro skills for recurring work
    - `add-provider-adapter`, `add-connector`, `add-component-type`, `add-tenant-scoped-endpoint`, `add-dataobs-monitor`, `write-db-migration`
    - _Requirements: 16.5_
  - [x] 1.3 Create one Coding Agent definition per workstream in `.kiro/agents/`
    - Eleven agents: control-plane, store, worker, aws-adapter, gcp-adapter, azure-adapter, observability, agents, frontend, connectors, quality-delivery
    - Each lists owned paths, forbidden paths, consumed contracts, skills and test commands
    - _Requirements: 16.1, 16.2, 16.3_
  - [x] 1.4 Create Kiro hooks in `.kiro/hooks/`
    - Run targeted tests on file save, block writes outside the active agent's owned paths, run secret scan before commit, flag Terraform changes without tenant tags
    - _Requirements: 16.6_
  - [x] 1.5 Write versioned contract documents and delivery process
    - `docs/contracts/`: `provider-contract.md`, `rest-api-v1.yaml`, `repository.md`, `observability-gateway.md`, `agent-protocol.md`, `tenancy.md`, `state-backend.md`, `governance.md`, `connector-contract.md`
    - `docs/delivery/parallel-workstreams.md` with branch naming and contract-first rule; update `.github/CODEOWNERS` per workstream path
    - _Requirements: 16.2, 16.7, 16.8_
  - [x] 1.6 Extend CI pipeline
    - Python tests with PostgreSQL and Elasticsearch service containers, frontend tests, `terraform fmt` and `validate`, Provider Contract and Connector Contract conformance jobs, tenant isolation job, gitleaks, Elasticsearch 9.6 service container
    - _Requirements: 16.9, 6.3, 20.16_

- [ ] 2. Persistent state and repository layer [WS2]
  - [x] 2.1 Define domain models, `Repository` protocol and `InMemoryRepository`
    - Tenant, user, membership, workspace, project, environment, blueprint, run, approval, connection, account, audit, usage, quota entities
    - Tenant-bound `for_tenant(ctx)` access; cross-tenant get returns `None`; audit repository is append and read only
    - _Requirements: 1.3, 1.4, 3.1, 3.4_
  - [x] 2.2 Implement `PostgresRepository`, Alembic migrations and row-level security
    - Forward-only migrations, `tenant_id` NOT NULL and indexed on every tenant table, RLS policies using `app.tenant_id`, audit hash chain, database role without UPDATE or DELETE on audit
    - _Requirements: 1.3, 3.1, 3.2, 3.3, 3.4, 3.7_
  - [x]* 2.3 Write property test for cross-tenant isolation of reads
    - **Property 1: Cross-tenant isolation of reads**
    - **Validates: Requirements 1.4, 3.6, 4.8, 14.5**
  - [x]* 2.4 Write property test for persistence round trip
    - **Property 8: Persistence round trip**
    - **Validates: Requirements 3.1**
  - [x]* 2.5 Write property test for audit of every mutation
    - **Property 9: Every mutation is audited**
    - **Validates: Requirements 3.3, 10.2, 20.13**
  - [x]* 2.6 Write property test for terminal run immutability
    - **Property 10: Terminal runs are immutable**
    - **Validates: Requirements 3.5**

- [ ] 3. Authentication, authorization and tenancy in the control plane [WS1]
  - [x] 3.1 Implement `TenantContext` and authenticators
    - _Partial: Follow-up: provisioning of hashed tenant API tokens (only legacy env tokens work outside tests) and a JWKS fetcher for OIDC are not wired yet._
    - `OidcAuthenticator` with JWKS cache and group-to-role mapping, `TokenAuthenticator` with hashed tokens, legacy env token mapping to default tenant
    - _Requirements: 1.2, 2.1, 2.5, 2.6, 2.7, 21.2_
  - [x] 3.2 Implement permission matrix and request guards
    - `require(permission)`, separation of duties, suspended-tenant write block, tenant id mismatch rejection
    - _Requirements: 1.7, 1.8, 2.2, 2.3, 2.4_
  - [x] 3.3 Implement tenant, workspace, project and environment routes under `/v1` with legacy aliases
    - _Partial: workspace and environment PUT/DELETE are implemented (cleanup wave 1). Remaining: tenant token provisioning, a JWKS fetcher for OIDC and a separate platform-operator role. The default tenant cannot be suspended._
    - Default tenant when none configured; legacy `/projects`, `/deployments` routes keep working; append audit event on each mutation
    - _Requirements: 1.1, 1.5, 3.3, 21.1, 21.2_
  - [x]* 3.4 Write property test for tenant context derivation
    - **Property 2: Tenant context comes only from the credential**
    - **Validates: Requirements 1.2, 1.7**
  - [x]* 3.5 Write property test for suspended tenants
    - **Property 3: Suspended tenants cannot write**
    - **Validates: Requirements 1.8**
  - [x]* 3.6 Write property test for role permissions
    - **Property 5: Role permissions and separation of duties**
    - **Validates: Requirements 2.2, 2.3, 2.4**
  - [x]* 3.7 Write property test for invalid credentials
    - **Property 6: Invalid credentials are rejected**
    - **Validates: Requirements 2.5**
  - [x]* 3.8 Write property test for identity provider group mapping
    - **Property 7: Identity provider group mapping**
    - **Validates: Requirements 2.6**

- [ ] 4. Secrets, connections and tenant accounts [WS1, WS3]
  - [x] 4.1 Implement `SecretResolver`, `SecretValue` and `Redactor`
    - Backends: AWS Secrets Manager, GCP Secret Manager, Azure Key Vault, `env` (dev only); tenant-scoped references; redaction of logs, errors and outputs
    - _Requirements: 4.4, 4.5, 4.6, 4.7_
  - [x] 4.2 Implement connection and tenant account routes
    - _Partial: Follow-up: `DefaultConnectionVerifier` is a scope and backend check only, with no read-only cloud call, and no cloud SecretBackend is registered yet, so non-env connections end `failed`._
    - Store only secret references; read-only verification before activation; supply-only accounts (no account creation); one account per environment; reject mismatched account on runs
    - _Requirements: 4.1, 4.2, 4.3, 4.8, 17.1, 17.2, 17.10_
  - [x]* 4.3 Write property test for secret non-disclosure
    - **Property 11: Secrets never leave the system**
    - **Validates: Requirements 4.1, 4.4, 4.6, 8.9, 10.3, 10.4, 13.7, 19.2**
  - [x]* 4.4 Write property test for tenant-bound secret resolution
    - **Property 12: Secret resolution is bound to tenant and mode**
    - **Validates: Requirements 4.5, 4.7**

- [ ] 5. Provider contract, registry and blueprints [WS1, WS4-6]
  - [x] 5.1 Implement `ProviderAdapter` protocol, `ProviderRegistry` and conformance suite (the `GET /v1/providers` route is WS1's and uses `ProviderRegistry.list()`)
    - Deviation: private defaults are checked by a static HCL scan; the plan-JSON check is opt-in (DPE_CONFORMANCE_TF_PLAN=1) because provider data sources call the API with mock credentials. `terraform test` with mock_provider is a follow-up.
    - Capability declaration, schema validation, render tagging, private network defaults, secret-free outputs; `GET /v1/providers`
    - _Requirements: 5.1, 5.4, 5.5, 6.1, 6.3, 6.4_
  - [x]* 5.2 Write property test for provider resolution and capability checking
    - **Property 13: Provider resolution and capability checking**
    - **Validates: Requirements 5.4, 5.6, 6.1**
  - [x]* 5.3 Write property test for resource tagging
    - **Property 14: Resource tagging**
    - **Validates: Requirements 5.8**
  - [x] 5.4 Implement blueprint model, validation and versioning
    - Environment-scoped immutable versions; schema and contract validation returning all errors; unsupported component and provider error naming both
    - _Requirements: 5.6, 7.1, 7.2_
  - [x]* 5.5 Write property test for validation reporting all errors
    - **Property 15: Blueprint validation reports all errors**
    - **Validates: Requirements 7.1**
  - [x]* 5.6 Write property test for append-only blueprint versions
    - **Property 16: Blueprint versions are append-only**
    - **Validates: Requirements 7.2**

- [ ] 6. Policy engine and deployment lifecycle [WS1]
  - [x] 6.1 Implement policy engine with default and tenant policies
    - Blocking and advisory severities, rule ids and remediation messages, evaluation stored per run
    - _Requirements: 7.3, 7.4, 7.5, 7.6_
  - [x] 6.2 Implement `can_apply` guard and plan, approve, apply, destroy, cancel routes
    - Approval type and plan reference checks, blueprint version match, separate destroy approval, outputs with sensitive values redacted
    - _Requirements: 8.1, 8.2, 8.3, 8.9, 8.10, 21.3_
  - [x]* 6.3 Write property test for policy gating of approval
    - **Property 17: Policy gating of approval**
    - **Validates: Requirements 7.3, 7.4, 7.5, 7.6**
  - [x]* 6.4 Write property test for the apply guard
    - **Property 18: Apply guard**
    - **Validates: Requirements 8.2, 8.3, 8.10, 13.4, 17.3**

- [~] 7. Checkpoint: core control plane
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 8. State backends and worker [WS3]
  - [x] 8.1 Implement `StateBackend` strategies
    - `tenant_account` (role assumption, state and lock in tenant account), `tfc_workspace` (tenant HCP Terraform workspace), `platform_managed` (dev and PoC only); `verify` checks access, lock and encryption; bootstrap module for tenant accounts
    - _Requirements: 17.3, 17.4, 17.5, 17.6, 17.7_
  - [x] 8.2 Implement job queue and isolated job runner
    - `SKIP LOCKED` claim, heartbeat, subprocess isolation, retries with backoff, cancel, interrupted-job recovery, redacted structured logs
    - _Requirements: 1.5, 8.4, 8.5, 8.6, 8.7, 15.5, 15.6_
  - [x] 8.3 Implement path and state key derivation and pre-run checks
    - Per tenant, project and environment working directory and state key; refuse jobs when account mismatches, backend inactive, or lock unavailable; single-account credentials per job
    - _Requirements: 1.6, 17.8, 17.9, 17.11_
  - [x]* 8.4 Write property test for work and state location injectivity
    - **Property 4: Work and state locations are injective per tenant, project, environment**
    - **Validates: Requirements 1.5, 1.6**
  - [x]* 8.5 Write property test for the retry bound
    - **Property 19: Retry bound**
    - **Validates: Requirements 8.6**
  - [x]* 8.6 Write property test for run log round trip
    - **Property 20: Run logs round trip**
    - **Validates: Requirements 8.7**
  - [x]* 8.7 Write property test for account and backend binding
    - **Property 30: Account and backend binding**
    - **Validates: Requirements 17.2, 17.9, 17.10, 17.11**
  - [x]* 8.8 Write property test for state backend activation
    - **Property 31: State backend activation and mode restriction**
    - **Validates: Requirements 17.6, 17.7**

- [ ] 9. Provider adapters and Terraform modules [WS4, WS5, WS6]
  - [x] 9.1 AWS adapter
    - Deviation: private defaults are checked by a static HCL scan; the plan-JSON check is opt-in (DPE_CONFORMANCE_TF_PLAN=1) because provider data sources call the API with mock credentials. `terraform test` with mock_provider is a follow-up.
    - Refactor `terraform/aws` into per-component modules; implement adapter, tags, private networking defaults, S3 and DynamoDB or lockfile state bootstrap; pass conformance suite
    - _Requirements: 5.2, 5.3, 5.7, 5.8_
  - [x] 9.2 GCP adapter
    - Deviation: private defaults are checked by a static HCL scan; the plan-JSON check is opt-in (DPE_CONFORMANCE_TF_PLAN=1) because provider data sources call the API with mock credentials. `terraform test` with mock_provider is a follow-up.
    - Refactor `terraform/gcp` into per-component modules; implement adapter, labels, private networking defaults, GCS state bootstrap; pass conformance suite
    - _Requirements: 5.2, 5.3, 5.7, 5.8_
  - [x] 9.3 Azure adapter with parity
    - Deviation: private defaults are checked by a static HCL scan; the plan-JSON check is opt-in (DPE_CONFORMANCE_TF_PLAN=1) because provider data sources call the API with mock credentials. `terraform test` with mock_provider is a follow-up.
    - Add VNet, subnets, NSGs, private endpoints and observability; per-component modules; Blob state bootstrap; capability matrix equal to AWS and GCP; pass conformance suite
    - _Requirements: 5.2, 5.3, 5.7, 5.8, 5.9_

- [ ] 10. Governance and route to live [WS1]
  - [x] 10.1 Implement governance profiles, promotion path, change requests and gate
    - Deviation: the gate takes a frozen `ChangeRequest` snapshot built by `GovernanceService`, not the stored record. The tenant default profile has its own route (`/v1/governance/profiles/default`). The security-findings field of a change request is an empty list until WS7 ingests findings. There are no list routes for change requests, freezes or packages.
    - Pure `GovernanceGate.evaluate`, N distinct approvers, windows, freezes, break-glass with review tasks, default profile with production floor
    - _Requirements: 18.1, 18.2, 18.3, 18.4, 18.5, 18.6, 18.7, 18.9, 18.10, 18.14_
  - [x] 10.2 Implement ServiceNow integration and implementation package
    - Deviation: the integration, package and ticket routes are additive and not yet in `rest-api-v1.yaml`. Channel notification is a `Notifier` protocol with a no-op default until WS7 provides channels.
    - `TicketClient` (create, get, update), tenant state and field mappings, ticket gate, package builder with JSON, import-set CSV and Markdown output, download when unconfigured
    - _Requirements: 18.8, 18.15, 18.16, 18.17, 18.18, 18.19, 18.20, 18.21_
  - [x] 10.3 Implement evidence bundles and drift detection
    - Deviation: bundles are stored in platform storage only (no tenant object-storage write or per-tenant encryption yet). Finalisation runs as a background task of the apply and destroy routes, and `GovernanceService.finalize` is the hook WS3 calls for worker runs (GET handlers are read-only). Drift is a callable `DriftService.run_due`; its scheduler, the refresh-only runner and a findings read route are open hand-offs to WS3, WS7 and WS1, tracked in `docs/contracts/governance.md` under "Hand-offs not yet wired".
    - Bundle with checksum and export; scheduled refresh-only plan job; drift findings; production drift creates an incident and notification
    - _Requirements: 18.11, 18.12, 18.13_
  - [x]* 10.4 Write property test for governance gate completeness
    - **Property 26: Governance gate completeness**
    - **Validates: Requirements 18.3, 18.5, 18.6, 18.7, 18.8**
  - [x]* 10.5 Write property test for break-glass requirements
    - **Property 27: Break-glass requirements**
    - **Validates: Requirements 18.9, 18.10**
  - [x]* 10.6 Write property test for the production approval floor
    - **Property 28: Production approval floor**
    - **Validates: Requirements 18.14**
  - [x]* 10.7 Write property test for evidence bundle integrity
    - **Property 29: Evidence bundle integrity**
    - **Validates: Requirements 18.11**
  - [x]* 10.8 Write property test for the ServiceNow ticket gate
    - **Property 33: ServiceNow ticket gate**
    - **Validates: Requirements 18.15, 18.16, 18.20**
  - [x]* 10.9 Write property test for implementation package round trip
    - **Property 34: Implementation package completeness and round trip**
    - **Validates: Requirements 18.17, 18.19**

- [ ] 11. Observability, delivery and SRE operations [WS7]
  - [x] 11.1 Implement collector rendering, registration and run telemetry
    - Extend `otel-config.yml.j2` with tenant attributes; register resources in DataObs after apply; default monitors catalog; dedicated mode IaC component; OTel spans for run state changes; observability opt-out audited
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7_
  - [x] 11.2 Implement Observability Gateway and health derivation
    - Tenant-scoped query builder with fixed tenant filter and index pattern, Kibana space per tenant, timeouts and circuit breaker, degraded status, `derive_health` with evidence
    - _Requirements: 1.9, 9.8, 9.9, 9.10, 12.5, 12.8_
  - [x] 11.3 Implement delivery and DevSecOps ingestion
    - Signed webhooks and normalizers for GitHub Actions, GitLab CI, Jenkins and Azure DevOps; SARIF, CycloneDX, image and secret scan importers; `compute_dora`; `correlate`; no-data results
    - _Requirements: 19.1, 19.2, 19.3, 19.4, 19.5, 19.6, 19.7, 19.8, 19.9, 19.10, 19.11, 19.12_
  - [x] 11.4 Implement SRE operations
    - Alert rules, ML anomaly jobs, SLO and burn rate, Cases via gateway; `AlertCorrelator` with change-window suppression; on-call schedules; standing approvals; Night_Shift scheduler; runbook catalog; handover reports
    - _Requirements: 20.1, 20.2, 20.3, 20.4, 20.5, 20.6, 20.7, 20.8, 20.9, 20.10, 20.11, 20.12, 20.14, 20.15_
  - [x]* 11.5 Write property test for tenant-bound collector configuration
    - **Property 22: Collector configuration is tenant-bound**
    - **Validates: Requirements 9.1**
  - [x]* 11.6 Write property test for tenant-scoped gateway queries
    - **Property 23: Gateway queries are tenant-scoped**
    - **Validates: Requirements 1.9, 9.8, 19.10, 20.15**
  - [x]* 11.7 Write property test for health derivation
    - **Property 24: Health derivation never invents health**
    - **Validates: Requirements 12.5, 12.8, 19.11**
  - [x]* 11.8 Write property test for DORA metrics
    - **Property 35: DORA metrics are consistent with events**
    - **Validates: Requirements 19.5, 19.11**
  - [x]* 11.9 Write property test for delivery correlation
    - **Property 36: Delivery correlation window**
    - **Validates: Requirements 19.8**
  - [x]* 11.10 Write property test for webhook signatures
    - **Property 37: Webhook signature verification**
    - **Validates: Requirements 19.12**
  - [x]* 11.11 Write property test for SLO calculations
    - **Property 38: SLO calculations**
    - **Validates: Requirements 20.2, 20.3**
  - [x]* 11.12 Write property test for alert grouping
    - **Property 39: Alert grouping conserves alerts**
    - **Validates: Requirements 20.5, 20.6, 20.7**
  - [x]* 11.13 Write property test for standing approval scope
    - **Property 40: Standing approval scope**
    - **Validates: Requirements 20.9, 20.10, 20.11**
  - [x]* 11.14 Write property test for handover reports
    - **Property 41: Handover report completeness**
    - **Validates: Requirements 20.12**
  - [x]* 11.15 Write property test for on-call resolution
    - **Property 42: On-call resolution**
    - **Validates: Requirements 20.14**

- [ ] 12. Incidents, remediation and agents [WS1, WS8]
  - [x] 12.1 Implement incident intake and remediation flow
    - Signed DataObs webhook mapped to tenant; incident list; remediation creates a normal change request; link run to incident; notification channels without secrets; day-2 operations as blueprint changes
    - _Requirements: 13.1, 13.3, 13.4, 13.5, 13.7, 13.8_
  - [x] 12.2 Extend the agent layer
    - Persist agent tasks, audit every call, `LLMProvider` abstraction with redaction and deterministic fallback, `IncidentAnalysisAgent`, `RemediationAgent`, permission allowlist read, generate, validate
    - _Requirements: 8.8, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 12.7, 13.2_
  - [x]* 12.3 Write property test that agents cannot apply
    - **Property 21: Agents cannot apply**
    - **Validates: Requirements 8.8, 10.6**
  - [x]* 12.4 Write property test for grounded analysis and remediation
    - **Property 25: Analysis and remediation outputs are grounded**
    - **Validates: Requirements 10.7, 12.7, 13.2**

- [ ] 13. Quotas and usage [WS1]
  - [x] 13.1 Implement quotas, usage records and cost estimates
    - Per-tenant quotas on projects, environments, concurrent runs and agent calls; usage records; estimate attached to plans; tenant-scoped usage endpoint
    - _Requirements: 14.1, 14.2, 14.3, 14.4, 14.5_
  - [x]* 13.2 Write property test for quota enforcement
    - **Property 32: Quota enforcement**
    - **Validates: Requirements 14.1, 14.2**

- [~] 14. Checkpoint: backend feature complete
  - Ensure all tests pass, ask the user if questions arise.

- [x] 15. Frontend console [WS9]
  - [x] 15.1 Add auth, tenant context, generated API client and role guards
    - OIDC login, tenant switcher, client generated from `rest-api-v1.yaml`, mock client retained, permission-driven route guards
    - Done: session, role guards, tenant badge, mock client, OIDC authorization-code flow with PKCE (state and nonce checks, in-memory tokens, refresh, sign-out), generated client (`npm run generate:api`, up-to-date test), tenant switcher component. Contract gap: `GET /v1/me` returns one tenant and the contract has no way to list memberships or choose a tenant, so the switcher shows the active tenant badge only until the contract adds one.
    - _Requirements: 11.5, 8.1_
  - [x] 15.2 Extend the build wizard
    - Provider list from registry, capability-filtered components, environment and account step, state backend step, policy, cost and security panels, approval screen, live run status and logs
    - _Requirements: 6.4, 6.5, 11.1, 11.2, 11.3, 11.4_
  - [x] 15.3 Build the monitor module
    - Resource inventory, resource detail with metrics, logs, traces, incidents and runs, streams, pipelines, data quality, lineage, shared time range, unknown and no-data states, evidence display, per-tenant refresh with pause when hidden, registration of existing infrastructure
    - _Requirements: 9.9, 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.8, 12.9_
  - [x] 15.4 Build delivery and SRE views
    - Deployment state and errors, pipelines, DORA, security findings and gates, SLOs and burn rate, anomalies, Alert_Zero metrics, on-call, standing approvals, handover reports
    - _Requirements: 19.1, 19.2, 19.4, 19.5, 19.7, 19.9, 19.11, 20.2, 20.4, 20.7, 20.12_
  - [x] 15.5 Build the fix flow
    - Incident detail, analysis with evidence links, remediation proposals, linked change request flow and cleared status
    - _Requirements: 12.7, 13.2, 13.3, 13.6, 11.8_
  - [x] 15.6 Build governance and admin screens
    - Governance profiles, promotion path, change requests with evidence, implementation package download and ServiceNow ticket creation, freezes, break-glass, drift findings, users and roles, connections, accounts, policies, quotas, channels, observability mode
    - _Requirements: 11.6, 18.1, 18.2, 18.4, 18.9, 18.11, 18.12, 18.17, 18.18, 18.19_
  - [x] 15.7 Write frontend tests
    - Component, route, role-rendering and accessibility tests (WCAG 2.1 AA for wizard, approval, monitoring and incident screens)
    - _Requirements: 11.5, 11.7_

- [ ] 16. Packaging, compatibility and end-to-end verification [WS10]
  - [x] 16.1 Build images, Helm chart and health endpoints
    - Images tagged by semantic version and Git SHA for API, frontend, worker and scheduled worker; Helm chart against external PostgreSQL, including the scheduled worker and the migration job; liveness and readiness endpoints
    - _Requirements: 15.1, 15.2, 15.3, 15.7_
  - [x] 16.5 Single-host docker-compose install mode
    - Production-style compose file using the same images, external PostgreSQL by default (bundled PostgreSQL for evaluation only), migrations step, install, upgrade and rollback guide, CI smoke test
    - _Requirements: 15.7, 15.8, 15.9_
  - [x] 16.6 Self-managed VM install mode without containers
    - Ansible role `ansible/roles/dpe`: versioned release directories, Python virtual environments, systemd units for API, worker and scheduled worker, Nginx for the frontend, external PostgreSQL, `current` symlink switch for upgrade and rollback; CI smoke test (Molecule or a systemd container)
    - User approved on review: `src/dpe/db_settings.py` and its callers outside the VM-install paths, `requires-python >=3.11` with the tech.md update, Ubuntu 22.04 unsupported for the pilot (Ubuntu 24.04 LTS and RHEL 9 supported), `ansible/requirements.yml` at the shared Ansible level
    - _Requirements: 15.7, 15.8, 15.9_
  - [x] 16.2 Add control plane OpenTelemetry metrics, traces and logs
    - Structured logs with redaction; traces and metrics for the API and worker
    - _Requirements: 15.4, 9.7_
  - [x] 16.3 Keep the CLI deploy path and legacy API compatible
    - `dpe` CLI uses the same adapters and state backend interface; existing tests pass or are updated only where requirements change them
    - _Requirements: 21.1, 21.3, 21.4, 21.5_
  - [x] 16.4 Write end-to-end tests
    - Plan, approve, apply on a mock provider; promotion to production with ServiceNow gate; incident to remediation; tenant isolation across two tenants; night shift with standing approval; Snowflake access request through approval, grant, use and revoke on a fake Snowflake
    - _Requirements: 8.2, 13.3, 18.3, 18.15, 20.9, 22.7, 22.9_
    - Note: Playwright suite in `tests/e2e` (mock and real modes, axe on every main page, CI job `e2e`). Night_Shift and Monitor views run against the real API (task 22.12; the standing approval is created through the API). Fixme: console submission of an access request (form scope fields do not match the API `AccessScope`); the real flow submits through the API. See `tests/e2e/README.md`.

- [ ] 17. External platform connectors [WS11]
  - [x] 17.1 Implement `Connector` contract, registry and plugin loader
    - Capability declaration, `plan_grant`, `apply_grant`, `revoke_grant`, `health`, `usage_telemetry`; registry keyed by platform id; plugin manifest schema, signature verification and sandboxed execution in the worker
    - _Requirements: 22.1, 22.17, 22.18, 22.20_
  - [x] 17.2 Implement the Snowflake connector
    - Key-pair and OAuth auth via secret references; dedicated role per request; privilege mapping for read and write; scope-limited grants; previewable SQL; revoke drops role and grants; `ACCOUNT_USAGE` telemetry; Private Link settings; conformance tests with a fake Snowflake
    - _Requirements: 22.2, 22.8, 22.9, 22.10, 22.16_
  - [x] 17.3 Implement access request lifecycle and governance
    - Request submission, policy evaluation, tenant approver and data owner approvals, separation of duties, governed grant job, resource registration, expiry, scheduled access reviews with revoke on timeout, production write rule, notifications, audit events, `/v1/access-requests` and `/v1/connectors` routes
    - _Requirements: 22.3, 22.4, 22.5, 22.6, 22.7, 22.11, 22.12, 22.13, 22.14, 22.15_
  - [x]* 17.4 Write property test for approved and bounded grants
    - **Property 43: Access grants are approved and bounded**
    - **Validates: Requirements 22.5, 22.6, 22.8, 22.13**
  - [x]* 17.5 Write property test for access grant lifecycle
    - **Property 44: Access grant lifecycle**
    - **Validates: Requirements 22.9, 22.14, 22.15**
  - [x]* 17.6 Write property test for plugin validation
    - **Property 45: Plugin manifest and signature validation**
    - **Validates: Requirements 22.17, 22.18**
  - [x]* 17.7 Write property test for connector registry
    - **Property 46: Connector registry round trip**
    - **Validates: Requirements 22.1, 22.20**

- [ ] 18. Licensing, ownership and branding assets [WS10]
  - [x] 18.1 Replace the license and add ownership files
    - Proprietary `LICENSE` owned by KJC InfoTech Limited (aligned with DataObs wording), `NOTICE`, `THIRD_PARTY_LICENSES.md`, license and owner in `pyproject.toml` and `frontend/package.json`, README license section, CHANGELOG entry, `SECURITY.md` and CONTRIBUTING updates
    - _Requirements: 23.1, 23.2, 23.3, 23.4_
  - [x] 18.2 Add branding assets and the notice helper
    - `branding/` with KJC InfoTech logo (light and dark SVG), favicon set, palette and usage rules; `notice()` helper used by package builder, evidence bundles, handover reports and API docs
    - _Requirements: 23.6, 23.7, 24.13_
  - [x] 18.3 Add the dependency license check to CI
    - Python and npm license scan against an approved allowlist that fails the build on violations
    - _Requirements: 23.5_
  - [ ]* 18.4 Write property test for notices in generated documents
    - **Property 48: Copyright notice in generated documents**
    - **Validates: Requirements 23.7**
    - Partial: `notice()`, `notice_markdown()` and `notice_html()` are tested in `tests/properties/test_property_48_copyright_notice.py`. The generated-document test is skipped until the package builder, evidence bundles and handover reports exist (10.2, 10.3, 11.x). Mark this task then.

- [x] 19. UI design system and branded experience [WS9]
  - [x] 19.1 Build the design system and branded app shell
    - Tokens, light and dark themes with persisted choice, reduced motion support, shared components, app shell with KJC InfoTech logo, tenant badge, footer notice, sign-in page, about dialog, favicon and title
    - _Requirements: 24.1, 24.2, 24.3, 24.8, 24.10, 24.12, 23.6_
  - [x] 19.2 Build the command center, topology diagram, states and command palette
    - Command center home, interactive Blueprint topology with health overlays, loading, empty, error and no-data states, command palette, responsive layouts
    - _Requirements: 24.4, 24.5, 24.6, 24.7_
  - [x] 19.3 Build the connector catalog and access request screens
    - Connector catalog, guided access request with SQL preview, approval screen, active grants, review tasks, revoke, plugin management
    - _Requirements: 22.19_
  - [x] 19.4 Add UI quality checks
    - Storybook, visual regression for both themes, axe contrast checks, Lighthouse budget for first meaningful paint under 2 seconds
    - _Requirements: 24.9, 24.11_

- [ ] 22. Pilot release on AWS (`v0.1.0-pilot`)
  - [x] 22.1 Elasticsearch-direct observability backend
    - `ObservabilityBackend` setting (`elasticsearch` default, `dataobs` later); collector exports straight to Elasticsearch 9.6; tenant index templates, data streams and Kibana space setup; Kibana alert rules call the signed DPE incident webhook; console hides data quality, lineage and pipeline views with a note
    - Backend part done (setting, collector, tenant setup, alert-rule incident source, `GET /v1/observability/status`, HTTP adapters, backend selection, alert source wired in API and scheduled worker, `python -m dpe_obs.setup_cli`). Follow-up: call tenant setup automatically after apply. Frontend part done in w3/frontend-security-pilot (views hidden by `capabilities`, DataObs note, backend and version in About).
    - _Requirements: 9.1, 9.3, 9.11, 9.12, 9.13_
  - [x] 22.2 AWS pilot kit
    - State bootstrap for the tenant account, example Blueprint, step-by-step plan, approve and apply guide that the user runs (agents never apply), rollback and teardown runbook, sandbox validation checklist covering sign-in, observability, governance and AWS apply
    - _Requirements: 5.2, 17.4, 8.2_
  - [x] 22.3 Mark unvalidated providers as preview
    - Provider registry carries a `validated` flag; Azure and GCP show as preview in the console until validated on real accounts
    - Backend part done (`validated` on registry listings and `GET /v1/providers`, all false). Frontend Preview badge done in w3/frontend-security-pilot (build wizard and admin connections).
    - _Requirements: 6.6_
  - [x] 22.4 Frontend dependency security upgrades
    - Clear all open Dependabot alerts: React Router 7.18.3 or later, Vite 6.4.6 or later, Vitest and @vitest/mocker 4.1.12 or later, tinypool 2.1.2 or later, esbuild 0.25.0 or later; list in `.agents/tasks/packaging/dependabot-open.tsv`
    - _Requirements: 16.9_
  - [x] 22.5 Release preparation
    - Deployment guide per install mode, security model, operator runbooks, release notes, version 0.1.0-pilot
  - [x] 22.6 AWS pilot enablement code
    - AWS Secrets Manager backend, role-assumption credential issuer, account identity verification in preflight and worker-side verification, state-backend routes, queue-backed plan to apply path and `python -m dpe_worker`
    - _Requirements: 4, 8, 17_
  - [x] 22.7 Bundled Elasticsearch and Kibana for the pilot (trial license)
    - Single-node Elasticsearch and Kibana 9.6.0 (official images and packages pinned by digest or sha512) in Helm (`values-pilot.yaml`), compose (`bundled-elastic` profile) and Ansible (`dpe_elastic` role) with TLS and authentication, explicit trial start, license detection in `GET /v1/observability/status`, license-aware capabilities and console notice, post-apply resource registration and default rules, separate Kibana signal token, install, pilot and runbook docs. Production uses customer endpoints.
    - _Requirements: 9.14 to 9.20_
  - [x] 22.8 Authentication realms
    - Ordered per-tenant realm chain (native local accounts with argon2id, lockout and admin TOTP, customer OIDC, JWT service accounts, hashed API tokens), role mappings, platform chain, `/v1/auth` routes, realm-aware sign-in and admin screens, bootstrap and host-side password reset
    - _Requirements: 2_
  - [x] 22.9 Product documentation and architecture
    - Customer-facing product docs (`docs/product`), architecture reference with decision records (`docs/architecture`), API reference rendered from `rest-api-v1.yaml` (`docs/api`), documentation index (`docs/README.md`), copyright footers from `dpe.notice`, and checks that every route and `DPE_*` setting named in the docs exists (`scripts/docs_tools.py`, CI job `docs-check`)
    - _Requirements: 20, 22_
  - [x] 22.10 Pilot fixes from wave-3 reviews
    - Governance reconcile from the worker and the scheduled tick (queue mode), log scrubbing on every logger with scrubbed tracebacks, one `DPE_DEV_MODE` parser, governed state-backend replace route, verification session names with tenant and verification id, secret-namespace tests on the notification channel and DataObs routes, isolation tests on PostgreSQL, OTel review test gaps
    - _Requirements: 4, 8, 17, 18_
  - [x] 22.11 Auth hardening
    - MFA enforced on every request and refresh for roles that need it (401 `mfa_required`, bearer step-up), role changes revoke sessions, access tokens bound to a live session (30 second cache) with realm, native-login-mode, user, lock and signing-key checks, MFA routes for native identities only, progressive per-account and per-(account, source) delays instead of hard lockout (burst audit), SSRF total deadline with negative cache, atomic bootstrap (`pending_delivery`), `DPE_TRUSTED_PROXIES` from Helm and install docs. Migration 0011.
    - _Requirements: 2_
  - [x] 22.12 Wire contract routes and add contract conformance
    - Serve the observability reads, delivery and security routes, the signed delivery webhook, the SRE routes and the agents routes; contract 1.12.0 documents the five served-but-missing operations; `tests/contract/test_contract_conformance.py` compares served and documented operations per method; generated client and docs regenerated
    - _Requirements: 7, 20, 22_

  - [x] 22.13 SRE persistence and Kibana sync
    - SRE records in PostgreSQL (migration 0012, repository 1.11.0) shared by the API and the scheduled worker, atomic standing-approval use, `HttpKibana` SLO, rule and ML job writes and deletes, desired-state PUT with per-item `sync_failed` marks and worker retry, fail-closed capability gate on quality and lineage
    - _Requirements: 20, 22_
  - [x] 22.14 Night_Shift scheduled wiring
    - Night_Shift in the scheduled worker tick (`DPE_NIGHTSHIFT_ENABLED`, `DPE_NIGHTSHIFT_TICK_SECONDS`, tenant setting `night_shift`), runbook runs and jobs under a consumed standing approval re-verified by `RunbookDispatchRunner`, one handover per shift, exactly once across two scheduled workers on PostgreSQL, axe e2e teardown budget
    - _Requirements: 20, 22_
  - [x] 22.15 Sign-in fixes and optional MFA for the pilot
    - Install modes pass `DPE_AUTH_*`, `DPE_BOOTSTRAP_*`, `DPE_TRUSTED_PROXIES` and `DPE_NIGHTSHIFT_*` as documented settings (compose, Helm values, VM `dpe_settings`); a non-AWS auth secret backend so local login works without AWS Secrets Manager; generic sign-in error for an unknown tenant; QR code on MFA enrolment; MFA optional for Tenant users with enrolment from the profile, Tenant `mfa_policy.required_roles`, MFA still required for platform operators
    - Property 50 (MFA policy) is implemented here in `tests/properties/test_property_50_mfa_policy.py`; 24.2 keeps Property 51 only
    - _Requirements: 2.13, 2.20, 2.21, 2.22, 15_
- [ ] 24. Release 0.2: roles, admin console, onboarding (not started)
  - [ ] 24.1 Roles and Role_Grants with tenant scope
    - `roles` and `role_grants` tables and migration, built-in Roles as records, custom Roles from the permission list, permissions in `TenantContext`, role mappings naming Roles, Tenant picker and `POST /v1/auth/session/tenant`, Tenant admins limited to own-Tenant scope, platform routes for cross-tenant Roles, admin screens
    - _Requirements: 2.2, 2.6, 2.10, 2.18, 2.19_
  - [ ]* 24.2 Property tests for MFA policy and role scope
    - **Property 50: MFA policy**, **Property 51: Role scope bounds access**
    - **Validates: Requirements 2.2, 2.13, 2.18, 2.19, 2.20**
  - [ ] 24.3 Admin console and DPE self-observability
    - `/admin` Tenant and platform sections, OpenTelemetry SDK in API, worker and scheduler, `dpe-platform-*` indices, platform gateway routes, DPE health view, default platform alerts
    - _Requirements: 25_
  - [ ] 24.4 Capability catalog
    - `docs/contracts/capability-catalog.yaml`, adapter declarations, `GET /v1/providers/{id}/capabilities`, Baseline_Platform resolution, AWS entries implemented as Terraform modules (S3, MSK, EMR Serverless, RDS, OpenSearch first; Bedrock, SageMaker, Athena, Glue, EKS, ECS next)
    - _Requirements: 28_
  - [ ] 24.5 AWS secure network model
    - Routable_VPC and Isolated_VPC modules, private NAT, Transit Gateway or peering attachment, gateway and interface endpoints per selected service, deny-by-default security groups, KMS per Environment, flow logs, policy rules `network.no_public_ip`, `network.no_igw_in_isolated`, `network.cidr_valid`
    - _Requirements: 27_
  - [ ] 24.6 Onboarding wizard and AWS account vending
    - Wizard with saved progress, existing-account path, `account_vending` Change_Request through a management-account Cloud_Connection, roles installed in the vended account, Blueprint and plan from the selections, submit for approval only
    - _Requirements: 17.1, 26_
  - [ ] 24.7 Telemetry profiles for AWS services
    - Telemetry_Profile per service in the plan, CloudWatch metric streams and log subscriptions through Firehose or the Elastic AWS integration, EDOT collector for hosts and containers, per-service dashboards, Alert_Rules and SLO templates, telemetry-arrival status per Platform_Resource
    - _Requirements: 29_
  - [ ]* 24.8 Property tests for network, catalog and telemetry
    - **Property 52**, **Property 53**, **Property 54**
    - **Validates: Requirements 26, 27, 28, 29**
  - [ ] 24.9 Marketplace extension point
    - `docs/contracts/marketplace-manifest.md`, validator, signature check shared with Connector_Plugin, registry, governed install; no products or UI
    - **Property 55**
    - _Requirements: 30_
  - [ ] 24.10 Catalog mappings for Azure, GCP, IBM Cloud, Oracle Cloud and VMware (preview)
    - _Requirements: 28.3_
- [ ] 23. Provider roadmap after the pilot (not started)
  - [ ] 23.1 Validate the Azure adapter on a real account
    - _Requirements: 5.2, 5.9_
  - [ ] 23.2 Validate the GCP adapter on a real account
    - _Requirements: 5.2_
  - [ ] 23.3 VMware adapter
    - _Requirements: 6.2_
  - [ ] 23.4 IBM Cloud adapter
    - _Requirements: 6.2_
  - [ ] 23.5 Oracle Cloud Infrastructure adapter
    - _Requirements: 6.2_

- [ ] 20. Elasticsearch 9.6 version gate [WS7]
  - [x] 20.1 Implement the Elasticsearch version check
    - Detect cluster and Kibana version, mark unsupported below 9.6, disable dependent SRE features, show status in console
    - _Requirements: 20.16, 20.17_
  - [x]* 20.2 Write property test for the version gate
    - **Property 47: Elasticsearch version gate**
    - **Validates: Requirements 20.16, 20.17**

- [~] 21. Final checkpoint
  - Ensure all tests pass, ask the user if questions arise.

## Follow-ups (cleanup wave 1)
Done on branch `cleanup/wave1-followups`:
- Postgres driver switched from psycopg to pg8000; migrations 0002 (tenants RLS, audit append-only triggers), 0003 (`agent_tasks`) and 0004 (workspace and environment grants).
- Agent tasks persist through the repository; one shared `Redactor`; per-run secrets bound with a `ContextVar`.
- PyJWT installed, so the three `PyJwtVerifier` tests run.
- Quota enforcement is atomic with the create in both repositories (`enforce_quota=True`).
- Workspace and environment `PUT` and `DELETE` work and no longer return 501.

Open on purpose:
- Tenant token provisioning.
- JWKS fetching for OIDC.
- A separate platform-operator role.
- The connection verifier read call.

Observation, not fixed here: `quota_used("agent_calls")` sums usage kind `agent.call`, but `AgentService` records `agent_call`, so the `agent_calls` quota never counts agent runs.

## Notes

- Tasks in the same wave of the dependency graph have no dependencies on each other, so different Coding Agents can run them in parallel.
- The frontend (task 15) builds against the mock client and the contract in `docs/contracts/rest-api-v1.yaml`, so it can start before the backend is complete.
- Each property test carries the tag `Feature: dpe-multitenant-platform, Property N` and runs at least 100 examples.
- Adding Snowflake-like platforms later needs a new connector and a conformance run. Adding VMware or other targets later needs a new adapter, Terraform modules and a conformance run, and no change to the control plane or frontend.

## Follow-ups (hardening wave 2)
Decided follow-ups are closed. Done on branch `hardening/wave2`:
- ws1 incidents and access issues 1-10: scheduled access review, expiry and incident clearance run as worker jobs (`src/dpe_worker/scheduled.py`). Grant, revoke and the sweep run in the worker, so connector code and the admin credential stay out of the API process. Suspended tenants are swept too, with an audit record. A connector integration is production unless it says otherwise (explicit boolean required). Remediation select is atomic (409 `remediation_already_selected`). Grants stuck in `approved` are retried by the worker. Incident webhooks dedupe by `source_ref` (migration 0008) and bad-signature audit events are rate limited. The agent-actor guard is in `AccessService.decide`. Rejection notices are stored per user (`access_notices`).
- ws7 items 1-2: Night_Shift reserves the triage record before enqueueing a runbook (triage persisted in the store), and delivery webhooks check the 1 MB body size before the HMAC.
- `\Z` end anchors in identifier checks and plugin network ports limited to 1-65535 (connector contract 1.1.0).
- Starlette 422 and 413 constants renamed.
- Tenant selection: `GET /v1/me` returns `memberships` (REST API 1.4.0, tenancy 1.3.0, repository 1.7.1 for `UserRepo.get_by_subject`). `TenantSwitcher` is wired in `AppShell`; a selection starts the OIDC flow against that membership's issuer and client id. A membership without an issuer is shown disabled. No route accepts a tenant id to choose scope.
- SSO bearer: the API accepts the access token only (`aud == oidc_audience`) and rejects ID tokens. The frontend default is `VITE_DPE_OIDC_BEARER=access_token`, and the `VITE_DPE_OIDC_*` variables are in the root `.env.example`.
Not finished:
- The scheduled worker entry point is `python -m dpe_worker.scheduled_main` (needs `DPE_DATABASE_URL`; connector client and secret backends are injected by deployment through `build_scheduled_tasks`). A Helm template that runs it is still outstanding (`helm/` does not exist yet).
- Memberships appear only for users that exist in the platform `users` table (matched by id or `idp_subject`). Nothing provisions users from the first OIDC sign-in yet, so an unprovisioned OIDC user sees the active tenant only.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2", "1.3", "1.4", "1.5", "18.1", "18.2"] },
    { "id": 1, "tasks": ["1.6", "2.1", "4.1", "5.1", "15.1", "19.1"] },
    { "id": 2, "tasks": ["2.2", "2.3", "2.6", "3.1", "4.3", "4.4", "5.4", "8.1", "15.2", "15.3", "15.4", "15.5", "15.6", "17.1", "18.3"] },
    { "id": 3, "tasks": ["2.4", "3.2", "5.2", "5.5", "5.6", "6.1", "8.2", "9.1", "9.2", "9.3", "11.1", "11.2", "15.7", "17.6", "17.7", "19.2", "19.3"] },
    { "id": 4, "tasks": ["3.3", "3.4", "3.5", "3.6", "3.7", "3.8", "4.2", "5.3", "6.2", "8.3", "8.5", "8.6", "11.3", "11.4", "11.5", "11.6", "11.7", "16.2", "17.2", "19.4", "20.1"] },
    { "id": 5, "tasks": ["2.5", "6.3", "6.4", "8.4", "8.7", "8.8", "10.1", "11.8", "11.9", "11.10", "11.11", "11.12", "11.14", "11.15", "12.1", "12.2", "13.1", "16.1", "16.3", "20.2"] },
    { "id": 6, "tasks": ["7", "10.2", "10.3", "10.4", "10.5", "10.6", "11.13", "12.3", "12.4", "13.2", "17.3"] },
    { "id": 7, "tasks": ["10.7", "10.8", "10.9", "17.4", "17.5", "18.4"] },
    { "id": 8, "tasks": ["14"] },
    { "id": 9, "tasks": ["16.4"] },
    { "id": 10, "tasks": ["21"] }
  ]
}
```
