---
inclusion: always
---

# Testing

## Approach

Example tests for flows and integrations. Property tests with Hypothesis (minimum 100 examples) for invariants. The numbered properties are in `design.md` under "Correctness Properties". Each property test carries this tag comment:

```python
# Feature: dpe-multitenant-platform, Property N: <text>
```

Add only the properties named in the task. If a new property seems needed, ask first.

## Levels and tooling

| Level | Tooling |
|---|---|
| Unit (pure functions: apply guard, health derivation, query scoping, redactor, path keys, quota checks) | pytest, Hypothesis |
| API (against `InMemoryRepository` and `PostgresRepository`) | FastAPI TestClient |
| Contract (provider and connector conformance, OpenAPI diff) | pytest, `terraform validate`, `terraform show -json` on mock plans |
| Integration (worker with fake runner, gateway against Elasticsearch 9.6 container, OIDC test issuer) | docker compose in CI |
| Frontend (components, routes, role rendering, accessibility) | Vitest, Testing Library, axe |
| End to end | Playwright with mock backends |
| IaC | `terraform fmt`, `validate`, tfsec or checkov, tag presence |

## Rules

- Existing tests live in `tests/` (`test_api_*.py`, `test_agents.py`, `test_secrets.py`, and others). Extend them, keep them passing, and do not duplicate coverage.
- Keep tests small. Use real code paths, not mocks that fake the behavior under test. Fakes are fine for external systems (cloud, DataObs, ServiceNow).
- Use smart generators that constrain to valid input space.
- Never put real secrets or real account ids in fixtures.
- Run tests in terminating mode: `PYTHONPATH=src pytest tests/<file>` and `npx vitest run` in `frontend/`.
- If a property fails, decide: test wrong, code bug, or spec gap. Do not change acceptance criteria without asking the user.
- Tenant-scoped code needs the isolation checks listed in `multitenancy.md`.
