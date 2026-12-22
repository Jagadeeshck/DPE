# Parallel Workstreams

Copyright (c) KJC InfoTech Limited. Proprietary.

- **Version:** 1.0.0
- **Owner:** WS10 (Quality and Delivery)
- **Requirements:** 16.1, 16.2, 16.7, 16.8

DPE is built by 11 workstreams. Each has one Coding Agent (`.kiro/agents/`), owned paths, exposed interfaces, and consumed interfaces. Shared interfaces live in `docs/contracts/` and are versioned.

## Workstreams

| WS | Workstream | Owned paths | Exposes | Consumes | CODEOWNERS team |
|---|---|---|---|---|---|
| 1 | Control plane, tenancy and governance | `src/dpe_api/` except store and gateway | REST API v1, `TenantContext`, governance gate | Repository, provider registry, gateway, state backend | `@KJC-InfoTech/ws-control-plane` |
| 2 | State and migrations | `src/dpe_store/`, `migrations/` | `Repository` protocol, RLS policies | PostgreSQL | `@KJC-InfoTech/ws-store` |
| 3 | Worker and state backends | `src/dpe_worker/`, `src/dpe_state/`, `src/dpe/runner.py` | `JobQueue`, `JobRunner`, `StateBackend` | Repository, provider registry, secrets | `@KJC-InfoTech/ws-worker` |
| 4 | AWS adapter | `src/dpe_providers/aws/`, `terraform/aws/` | `ProviderAdapter` (aws) | Provider contract, state backend | `@KJC-InfoTech/ws-aws-adapter` |
| 5 | GCP adapter | `src/dpe_providers/gcp/`, `terraform/gcp/` | `ProviderAdapter` (gcp) | Provider contract, state backend | `@KJC-InfoTech/ws-gcp-adapter` |
| 6 | Azure adapter | `src/dpe_providers/azure/`, `terraform/azure/` | `ProviderAdapter` (azure) | Provider contract, state backend | `@KJC-InfoTech/ws-azure-adapter` |
| 7 | Observability, delivery and SRE | `src/dpe_obs/`, `ansible/roles/otel/`, `helm/dataobs-embed/` | `ObservabilityGateway`, collector templates, delivery and SRE services | DataObs API, Elasticsearch and Kibana 9.6+, repository | `@KJC-InfoTech/ws-observability` |
| 8 | Agents | `src/dpe_agents/` | `Agent`, `LLMProvider` | Gateway (read), repository (audit) | `@KJC-InfoTech/ws-agents` |
| 9 | Frontend | `frontend/` | Console UI | REST API v1 | `@KJC-InfoTech/ws-frontend` |
| 10 | Quality, delivery, licensing, branding | `branding/`, `LICENSE`, `NOTICE`, `THIRD_PARTY_LICENSES.md`, `.github/`, `tests/e2e/`, `helm/dpe/`, `Dockerfile`, `docs/contracts/`, `docs/delivery/` | CI, charts, contract documents, conformance suites | All | `@KJC-InfoTech/ws-quality-delivery` |
| 11 | External connectors | `src/dpe_connectors/`, `docs/contracts/connector-contract.md` | `Connector`, `ConnectorRegistry` | Repository, secrets, worker, gateway | `@KJC-InfoTech/ws-connectors` |

Notes:

- Team handles are placeholders. Replace them with real GitHub teams before enabling "Require review from Code Owners".
- `docs/contracts/` is owned by WS10 as custodian. The producer workstream of each contract is a co-owner of that file (see `docs/contracts/README.md` and `.github/CODEOWNERS`).
- Paths not listed here (`docs/`, `tests/` unit suites, `scripts/`, `examples/`, `config/`, `puppet/`, `src/dpe/` except `runner.py`) stay with the fallback owner until a task assigns them. A change to them needs WS10 review.

## Branch naming

```
ws-<n>/<topic>
```

- `<n>` is the workstream number (1 to 11).
- `<topic>` is a short kebab-case description, for example `ws-2/audit-hash-chain`, `ws-7/gateway-tenant-filter`.
- A contract change uses the producer's number and a `contract-` prefix: `ws-1/contract-governance-v1-1`.
- One branch changes paths of one workstream. A branch that needs paths of another workstream is split, or the other workstream's owner co-authors it.

## Contract-first rule (Requirement 16.7)

1. When two workstreams share an interface, the interface is first written in `docs/contracts/` in its own pull request.
2. The consumer starts implementing only after version 1 of that contract is merged. Implementation PRs link the contract version they use.
3. A contract change is a separate PR that merges before implementation PRs that depend on it. Versioning and compatibility rules are in `docs/contracts/README.md`.
4. A contract change needs approval from the producer owner and from each consumer owner.
5. If an implementation needs behavior that the contract lacks, stop, propose the contract change, and wait for its merge. Do not work around it by importing another workstream's internals.
6. Use fakes that satisfy the contract (for example `InMemoryRepository`, a fake gateway) while the real implementation is not ready.

## Review rules (Requirement 16.8)

1. `.github/CODEOWNERS` maps each owned path to the workstream team. Branch protection requires code owner review.
2. A pull request that changes a path owned by another workstream needs approval from that workstream's code owner. CI fails the check when that approval is missing. The CI job compares changed paths to CODEOWNERS and the PR's branch workstream number.
3. The author's own workstream owner reviews the rest of the change.
4. Changes to security-sensitive files (`.github/workflows/`, `.gitleaks.toml`, `src/dpe_api/auth*`, `migrations/`) need the WS10 owner or the designated security reviewer in addition.
5. No self-approval. At least one approver who did not author the change.
6. A PR must pass the CI jobs of Requirement 16.9 (Python tests, frontend tests, Terraform validation, Provider and Connector contract conformance, tenant isolation tests, secret scanning) before merge.
7. Merge conflicts in shared files are resolved by the owner of the file, not by the author of the other change.
8. Each PR states: workstream number, contract versions used, requirements covered, and tests run.

## Cross-workstream requests

If a task needs a change in a path you do not own:

1. Open an issue labeled `ws-<owner>` describing the needed interface or change.
2. If the need is an interface, write the contract PR first.
3. The owning workstream implements the change, or approves a PR you author on its path.

## Change log

- 1.0.0: initial version.
