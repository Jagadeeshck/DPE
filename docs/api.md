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
