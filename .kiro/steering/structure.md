---
inclusion: always
---

# Repository structure and ownership

## Existing layout

- `src/dpe/` deploy engine (cli, commands, config, runner, secrets, terraform, tfvars, config_management)
- `src/dpe_api/` FastAPI control plane (app, auth, store, jobs, policy, audit, models, dependencies)
- `src/dpe_agents/` deterministic agents (requirement, architecture, cost, security, iac, validation, ops, orchestrator)
- `frontend/` React wizard (`src/api`, `src/components`, `src/state`, `src/styles`, `src/test`)
- `terraform/{aws,gcp,azure}/` flat Terraform per cloud
- `ansible/roles/{elasticsearch,kafka,otel,rdbms,spark}`, `puppet/`
- `tests/` pytest suites, `docs/`, `config/`, `scripts/`, `examples/`, `.github/`

## Target layout (created by spec tasks)

`src/dpe_store/`, `migrations/`, `src/dpe_worker/`, `src/dpe_state/`, `src/dpe_providers/{aws,gcp,azure}/`, `src/dpe_obs/`, `src/dpe_connectors/`, `terraform/<provider>/modules/<component>`, `helm/dpe/`, `helm/dataobs-embed/`, `branding/`, `docs/contracts/`, `docs/delivery/`, `tests/e2e/`, `tests/provider_contract/`, `NOTICE`, `THIRD_PARTY_LICENSES.md`.

## Workstreams and owned paths

| WS | Workstream | Owned paths |
|---|---|---|
| 1 | Control plane, tenancy, governance | `src/dpe_api/` (except store and gateway) |
| 2 | State and migrations | `src/dpe_store/`, `migrations/` |
| 3 | Worker and state backends | `src/dpe_worker/`, `src/dpe_state/`, `src/dpe/runner.py` |
| 4 | AWS adapter | `src/dpe_providers/aws/`, `terraform/aws/` |
| 5 | GCP adapter | `src/dpe_providers/gcp/`, `terraform/gcp/` |
| 6 | Azure adapter | `src/dpe_providers/azure/`, `terraform/azure/` |
| 7 | Observability, delivery, SRE | `src/dpe_obs/`, `ansible/roles/otel/`, `helm/dataobs-embed/` |
| 8 | Agents | `src/dpe_agents/` |
| 9 | Frontend | `frontend/` |
| 10 | Quality, delivery, licensing, branding | `branding/`, `LICENSE`, `NOTICE`, `THIRD_PARTY_LICENSES.md`, `.github/`, `tests/e2e/`, `helm/dpe/`, `Dockerfile`, `docs/contracts/` |
| 11 | External connectors | `src/dpe_connectors/`, `docs/contracts/connector-contract.md` |

Stay inside the owned paths of your workstream. If a change needs another workstream's path, change the contract first and ask for that owner. Details in `parallel-delivery.md`.

## Contracts

Versioned documents in `docs/contracts/`: `provider-contract.md`, `rest-api-v1.yaml`, `repository.md`, `observability-gateway.md`, `agent-protocol.md`, `tenancy.md`, `state-backend.md`, `governance.md`, `connector-contract.md`. Do not implement against an interface whose contract does not exist yet.
