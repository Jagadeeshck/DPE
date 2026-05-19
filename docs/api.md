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
