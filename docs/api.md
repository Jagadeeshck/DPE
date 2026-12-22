# DPE API (MVP local control plane)

Run locally:

```bash
uvicorn dpe_api.app:app --reload
```

## Endpoints

- `GET /health`
- `POST /projects`
- `GET /projects/{project_id}`
- `POST /blueprints/validate`
- `POST /deployments/plan`
- `POST /deployments/apply`
- `GET /deployments/{deployment_id}`
- `GET /deployments/{deployment_id}/logs`

## Notes and limitations

- MVP/local only.
- State is in-memory.
- Do not expose publicly without authentication.
- `apply` can create cloud resources and must be protected in future work.
- CI runs `python -m compileall scripts src tests` and `python -m pytest -q`.
- API deployment tests mock the deployment runner, so no Terraform apply or cloud credentials are required.
- Future work: auth, approval gates, persistent DB, and agent orchestration.

## Deployment approval lifecycle

1. Create project.
2. Validate blueprint.
3. Create plan deployment (`POST /deployments/plan`).
4. Wait for status `succeeded`.
5. Approve plan (`POST /deployments/{deployment_id}/approve`).
6. Apply with `plan_deployment_id` (`POST /deployments/apply`).
7. Check status/logs endpoints.

Example approve:
```bash
curl -X POST http://localhost:8000/deployments/<plan_id>/approve \
  -H 'content-type: application/json' \
  -d '{"decided_by":"operator","comment":"approved"}'
```

Example apply:
```bash
curl -X POST http://localhost:8000/deployments/apply \
  -H 'content-type: application/json' \
  -d '{"project_id":"<id>","plan_deployment_id":"<plan_id>","config":{...}}'
```

## Authentication and roles

- `GET /health` is public.
- All other API endpoints require authentication by default.
- `DPE_API_TOKEN` enables single-token local admin mode (`Authorization: Bearer <token>` as `local-admin/admin`).
- `DPE_API_USERS` supports a JSON token-to-user/role map for multi-user RBAC.
- `DPE_API_ALLOW_UNAUTHENTICATED_DEV=true` enables explicit local dev-only unauthenticated mode (`dev-user/admin`).

| Role | Permissions |
|---|---|
| viewer | Read projects, deployments, logs |
| builder | Viewer + create projects, validate blueprints, create plans |
| approver | Viewer + approve/reject plan deployments |
| admin | Full access, including apply |

```bash
curl -H "Authorization: Bearer $DPE_API_TOKEN" http://localhost:8000/projects/<id>
```

## Policy evaluation

`POST /policies/evaluate` evaluates deployment guardrails before plan/apply. Blocking findings prevent execution.

Example response:

```json
{
  "allowed": false,
  "findings": [
    {
      "code": "PLAINTEXT_SECRET",
      "severity": "blocking",
      "message": "Plaintext secret detected for db.api_token.",
      "remediation": "Use secret_ref or value_from_env secret mapping instead of plaintext.",
      "field": "data_platforms.db.api_token"
    }
  ]
}
```

## Audit events

`GET /audit/events?project_id=<id>&deployment_id=<id>` returns redacted audit records.

Example response:

```json
{
  "events": [
    {
      "id": "...",
      "event_type": "deployment_plan_requested",
      "actor": "local-admin",
      "project_id": "...",
      "deployment_id": "...",
      "created_at": "2026-01-01T00:00:00Z",
      "summary": "Deployment plan requested",
      "metadata": {}
    }
  ]
}
```

## Incidents, remediation and day-2 changes (v1)
Routes under `/v1`, tenant from the credential only. Contract: `docs/contracts/rest-api-v1.yaml` 1.2.0.
- `PUT /integrations/dataobs` (admin) stores the webhook registration: a SecretRef scoped to the tenant that points at
  the HMAC key. The response carries `registration_id`.
- `POST /hooks/dataobs/incidents` takes `X-DPE-Registration` (the registration id) and `X-DPE-Signature`
  (`sha256=<hex>`, HMAC-SHA256 over the raw body). A bad signature returns 401 and appends the audit event
  `security.webhook_signature_invalid` to the tenant. The same `incident_id` is never stored twice.
- `GET /incidents`, `GET /incidents/{id}`, `POST /incidents/{id}/analyze`, `GET|POST /incidents/{id}/remediations`.
  Proposals are stored. Nothing is applied.
- `POST /incidents/{id}/remediations/{remediation_id}/select` creates blueprint version N+1 and a plan run linked to
  the incident. Approve and apply with the normal `/deployments/*` routes.
- `POST /incidents/{id}/evaluate-clearance` records `cleared` after the observation window (tenant setting
  `incident_observation_window_seconds`, default 900) when the observation source reports healthy.
- `POST /environments/{id}/day2-changes` with `operation` `scale`, `config_change`, `upgrade` or `destroy`.
- `GET|POST /notification-channels`, `DELETE /notification-channels/{id}` (admin). Channels hold a SecretRef, never a
  secret value. No sender is configured by default, so nothing is delivered until deployment injects one.

## Connectors and access requests (v1)
Routes under `/v1`, tenant from the credential only. Contract: `docs/contracts/rest-api-v1.yaml` 1.2.0 and `docs/contracts/connector-contract.md` 1.0.1.
- `GET /connectors` lists the catalog with the tenant's `data_owner`. `PUT /integrations/connectors/{platform}` (admin) stores the admin credential as a SecretRef plus non-secret `config`, including optional `data_owner` (user id) and `production` (boolean).
- `POST /access-requests` (builder or above) takes `platform_id`, `access_mode` (`read` or `write`), `scope` (`databases`, `schemas` as `[db, schema]`, `tables` as `[db, schema, table]`, `warehouses`), `justification`, `duration` (ISO 8601 `PnW`, `PnD`, `PTnHnMnS`, at most 366 days) and optional `principal`. The response shows the policy results and the exact statements the grant would run (`plan_preview`). Write access to a production platform returns 409 `policy_blocking` (`ACCESS_WRITE_PRODUCTION`) unless the governance profile allows external writes (default: not allowed).
- `POST /access-requests/{id}/approve` and `/reject`: an approver or admin counts as tenant approver, the integration's `data_owner` counts as data owner. The grant needs every required approval and no rejection. The requester can never approve or reject (403 `separation_of_duties`). A rejection stores the comment as `reason`, notifies the notification channels (`access_request.rejected`) and creates no permission.
- After the last approval a background job plans the grant, checks the plan against the approved mode and scope, applies it, registers an `external_platform` platform resource and sets the request `active`. If the connector credential cannot be used the request returns to `approved`.
- `POST /access-requests/{id}/revoke` (requester, approver or admin) removes the permissions on the platform. `GET /access-grants?state=` lists grants. `POST /access-grants/{id}/review` (approver or admin) completes a review.
- Tenant settings `access_review_interval_days` and `access_review_grace_days` (default 7) turn on scheduled reviews. `AccessReviewScheduler.run_once()` expires grants, marks due grants `review_due`, notifies (`access_review.due`) and revokes grants that were not reviewed by the deadline. Nothing starts it automatically yet, and suspended tenants are skipped.
- `POST /connector-plugins` (admin) takes JSON `{package_b64, signature_b64}`, extracts the zip safely and verifies it with `PluginLoader.install`. A failed check returns 422 `plugin_rejected` with the check name. No key is trusted by default, so every install is rejected until trusted keys are configured.
- Connectors run in the API process through a background task until a worker exists. The default Snowflake client factory has no client, so grants stay `approved` until deployment injects one.
