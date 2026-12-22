---
inclusion: always
---

# Technology and commands

## Stack

| Layer | Choice |
|---|---|
| Backend, workers, agents | Python 3.10+, FastAPI, Pydantic |
| Persistence (target) | PostgreSQL with Alembic migrations and row-level security. `InMemoryRepository` stays for tests and local mode |
| Job queue (target) | Database-backed, `SELECT ... FOR UPDATE SKIP LOCKED`, each job in an isolated subprocess or Kubernetes Job |
| Frontend | TypeScript, React 18, Vite, Vitest, Testing Library |
| Infrastructure | Terraform (OpenTofu-compatible), Ansible, Puppet |
| Observability | OpenTelemetry collector, DataObs on Elasticsearch and Kibana **9.6 or later** |
| Packaging (target) | Docker images tagged by semantic version and Git SHA, Helm chart against external PostgreSQL |
| Tests | pytest, Hypothesis (min 100 examples per property), FastAPI TestClient, Vitest, Playwright (e2e), axe |

## Commands

Run from the repo root.

- Install: `make install`
- Python tests: `PYTHONPATH=src pytest tests/` (or `make test`)
- Lint: `make lint` (flake8 max line 120, black)
- Frontend (in `frontend/`): `npm test` (vitest run), `npm run lint` (tsc --noEmit), `npm run build`
- Terraform check: `terraform fmt -check` and `terraform validate` in each `terraform/<provider>` directory. Do not run `terraform apply` from an agent session.

Always run tests in terminating mode (`vitest run`, never watch mode).

## Conventions

- Match the existing style in the file you edit. Python line length is 120.
- Use `from __future__ import annotations` and type hints in new Python modules where nearby code does.
- Shared interfaces are `Protocol` classes defined in the contract documents in `docs/contracts/`.
- Schema changes go through versioned, forward-only migrations only.
- Do not add dependencies without a reason. Record license-relevant additions in `THIRD_PARTY_LICENSES.md` once it exists.
