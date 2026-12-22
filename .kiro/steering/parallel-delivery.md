---
inclusion: manual
---

# Parallel delivery workflow

Several coding agents build DPE at once, one per workstream. Include this file with `#parallel-delivery` when planning or starting a slice. Process doc: `docs/delivery/parallel-workstreams.md`.

## The 11 workstreams

| WS | Name | Agent | Owned paths | Exposes | Consumes |
|---|---|---|---|---|---|
| 1 | Control plane, tenancy, governance | control-plane | `src/dpe_api/` (except store, gateway) | REST API v1, `TenantContext` | Repository, Registry, Gateway |
| 2 | State and migrations | store | `src/dpe_store/`, `migrations/` | `Repository` protocol, RLS policies | PostgreSQL |
| 3 | Worker and state backends | worker | `src/dpe_worker/`, `src/dpe_state/`, `src/dpe/runner.py` | `JobQueue`, `JobRunner`, `StateBackend` | Repository, Registry, Secrets |
| 4 | AWS adapter | aws-adapter | `src/dpe_providers/aws/`, `terraform/aws/` | `ProviderAdapter` | Provider contract |
| 5 | GCP adapter | gcp-adapter | `src/dpe_providers/gcp/`, `terraform/gcp/` | `ProviderAdapter` | Provider contract |
| 6 | Azure adapter | azure-adapter | `src/dpe_providers/azure/`, `terraform/azure/` | `ProviderAdapter` | Provider contract |
| 7 | Observability, delivery, SRE | observability | `src/dpe_obs/`, `ansible/roles/otel/`, `helm/dataobs-embed/` | `ObservabilityGateway`, collector templates, delivery and SRE services | DataObs API, Elasticsearch and Kibana 9.6+ |
| 8 | Agents | agents | `src/dpe_agents/` | `Agent` protocol, `LLMProvider` | Gateway (read), Repository (audit) |
| 9 | Frontend | frontend | `frontend/` | Console UI | REST API v1 |
| 10 | Quality, delivery, licensing, branding | quality-delivery | `branding/`, `LICENSE`, `NOTICE`, `THIRD_PARTY_LICENSES.md`, `.github/`, `tests/e2e/`, `helm/dpe/`, `Dockerfile`, `docs/contracts/` | CI, charts, contract docs | All |
| 11 | External connectors | connectors | `src/dpe_connectors/`, `docs/contracts/connector-contract.md` | `Connector`, `ConnectorRegistry` | Repository, Secrets, Worker, Gateway |

Agent definitions live in `.kiro/agents/`. Shared tests under `tests/` belong to the workstream whose code they test.

## Branch naming

`ws-<n>/<topic>`, for example `ws-3/state-backend-tenant-account`. One branch per slice, one focused PR per branch. Do not merge your own PR without review from the owner of any path you touched (CODEOWNERS).

## Contract-first rule

1. When two workstreams share an interface, write or update the versioned contract in `docs/contracts/` first (WS10 owns the folder, the producing workstream drafts).
2. A workstream starts implementing against an interface only after the first version of its contract exists.
3. Breaking a contract needs a version bump and notice to every consumer.
4. If your change needs a path owned by another workstream, stop and request it. Do not edit it.

## Slice routine

1. Read the spec task, requirements and the contracts you consume.
2. Branch `ws-<n>/<topic>`. Change only owned paths.
3. Make the smallest change that proves the task. Run the narrowest tests, then the tenant isolation and secret scan if you touched tenant data or config.
4. Open a focused PR with task id, contract version, and test evidence. Hand off.
