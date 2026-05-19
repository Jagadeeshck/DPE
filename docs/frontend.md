# Frontend MVP

## Local development

```bash
cd frontend
npm install
npm run dev
```

By default the frontend calls `VITE_DPE_API_URL` or `http://localhost:8000`.

## Environment variables

- `VITE_DPE_API_URL`: backend API URL.
- `VITE_DPE_USE_MOCK=true`: use deterministic mock API client.

## Mock mode

Mock mode supports project creation, blueprint validation, plan creation, deployment status, and logs for local demos without backend availability.

## Limitations

- MVP has a simple rules-based assistant panel (no LLM calls).
- MVP supports plan-first workflows; apply is intentionally disabled.
- Provider sections are placeholders and should be customized before real deployment.

## Safety model

- Plan-first flow defaults to validation and planning.
- Secrets are reference-only via `value_from_env` and not persisted in UI.
