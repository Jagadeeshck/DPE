---
inclusion: fileMatch
fileMatchPattern: "frontend/**"
---

# Frontend rules

React 18 + TypeScript + Vite in `frontend/`. Tests: Vitest and Testing Library (`npm test` runs `vitest run`). Type check: `npm run lint`. Current code: `src/api` (dpeClient, mockClient, types), `src/components` (wizard steps and panels), `src/state/builder.ts`, `src/styles/app.css`.

## Rules

- All data comes from the REST API v1 (`docs/contracts/rest-api-v1.yaml`). Observability data comes only through the Observability_Gateway endpoints under `/v1/observability/*`. Never call DataObs or Elasticsearch directly from the browser.
- The UI never sends a tenant id to choose scope. The tenant comes from the signed-in credential. Show a tenant badge from the session.
- Render only features the user's role permits (viewer, builder, approver, admin). Enforcement stays on the server.
- Providers and their supported components and modes come from `GET /v1/providers`, not a hard-coded list. Hide or disable unsupported options.
- Show an explicit "unknown" or "no data" state when there is no observation. Never default to healthy. Show evidence (source, observation time) for each health status.
- Before an approval is requested, show Blueprint, plan summary, policy results, cost estimate and security findings.
- Run status and logs refresh without page reload. Live refresh uses the tenant's interval and pauses while the page is hidden.
- Never display or store raw secret values. Forms take secret references.
- Accessibility: WCAG 2.1 AA for the wizard, approval, monitoring and incident screens. Add axe checks. Support `prefers-reduced-motion`.
- Design system in `frontend/src/design`: tokens, light and dark themes (stored in local storage, OS default), shared components. Use tokens, not literal colors.
- Branding assets are imported from `branding/` only. See `branding.md`.
- Tests: component and route tests, role rendering, accessibility. Keep them in `*.test.tsx` next to the source or in `src/test`.
