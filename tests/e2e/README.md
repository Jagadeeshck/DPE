# End-to-end tests (Playwright)

Two run modes, chosen with `E2E_MODE=mock|real|all` (default `all`):

- **mock** (`tests/mock/`): the console built with `VITE_DPE_USE_MOCK=true`. No backend.
- **real** (`tests/real/`): the console against `harness/server.py`, which runs the real FastAPI app with the
  in-memory repository, a fake Terraform runner, and fakes for Snowflake, ServiceNow, the Elasticsearch health gateway,
  secrets and notifications, all wired through `app.dependency_overrides`. A test-only `/__e2e` router seeds data and
  drives the worker side (scheduled tick, clock, TOTP for a setup key). Production code never imports `harness/`.

Run from this directory:

```sh
npm install --cache /tmp/dpe-npm-cache
npx playwright install chromium
(cd ../../frontend && npm install --cache /tmp/dpe-npm-cache)
DPE_E2E_PYTHON=../../.venv/bin/python npx playwright test          # both modes, headless
E2E_MODE=mock npx playwright test                                  # one mode
```

The console is built once per mode into the system temp directory and served with `vite preview`. Traces and
screenshots are kept for failed tests in `test-results/`; CI uploads them.

Passwords used for native sign-in are generated per run, sent only to the harness and never logged. API tokens are
test-only values of the form `<tenant>-<role>`.

## Known gaps (need changes outside `tests/e2e`)

- Night_Shift against the real API is skipped: `/v1/standing-approvals`, `/v1/nightshift/handovers`, `/v1/slos` and
  `/v1/oncall/schedules` are not mounted in `dpe_api`. The console side runs in mock mode.
- The access-request form sends scope fields `database`, `schema`, `table`, `warehouse` as strings; the API expects
  `databases`, `schemas`, `tables`, `warehouses` lists, so a console submission is rejected (`test.fixme`). The real
  flow submits through the API and does approval, grant view and revoke in the console.
- The console has no apply control and its approvals list needs `GET /v1/deployments`, which the API does not have.
  Real-mode flows 1 to 3 do approve, apply and remediation selection through the REST API and check the console views.
- axe: `label-content-name-mismatch` on topology node groups is allow-listed in `lib/console.ts` (frontend finding).
- The mock client numbers new records from 1, so the first new access request reuses the seeded id `ar-1`.
