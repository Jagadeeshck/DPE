# DPE console (frontend)

React 18, TypeScript and Vite. KJC InfoTech branded, light and dark themes. Colors come from `branding/tokens.json` through CSS variables.

## Run

```
npm install
VITE_DPE_USE_MOCK=true npm run dev     # in-memory mock API, no backend needed
VITE_DPE_API_URL=https://dpe.example npm run dev   # real control plane
```

## Test and build

```
npm run lint            # tsc --noEmit
npx vitest run          # unit, route, role, axe and theme tests (terminating mode)
npm run build
npm run check:bundle    # fails when a JS chunk in dist exceeds 300 kB gzipped
```

## Mock mode and roles

With the mock, the sign-in page offers demo roles (viewer, builder, approver, admin). You can also sign in with the token `demo:viewer`, `demo:builder`, `demo:approver` or `demo:admin`. The tenant always comes from the session (`GET /v1/me`), never from the UI. Route guards only hide UI. The server enforces permissions. A suspended tenant sees every page read-only.

## Sign-in (OIDC) and tenants
SSO is an OIDC authorization-code flow with PKCE (S256) for a public browser client. There is no client secret.
| Variable | Meaning |
|---|---|
| `VITE_DPE_OIDC_AUTHORITY` | Issuer URL. Discovery reads `<authority>/.well-known/openid-configuration`. Required for SSO. |
| `VITE_DPE_OIDC_CLIENT_ID` | Public client id. Required for SSO. |
| `VITE_DPE_OIDC_REDIRECT_URI` | Optional. Default `<origin>/auth/callback`. Register it at the provider. |
| `VITE_DPE_OIDC_SCOPE` | Optional. Default `openid profile email`. Add `offline_access` if the provider needs it to issue refresh tokens. |
| `VITE_DPE_OIDC_BEARER` | Optional. `access_token` (default) or `id_token`: which JWT is sent to the API. It must carry the audience in the tenant's `oidc_audience`. |
Tokens stay in memory and are refreshed one minute before expiry when the provider issues a refresh token. Without one, the session ends at expiry. A page reload loses the tokens, so the user signs in again. Only the short-lived sign-in transaction (state, nonce, code verifier) is kept in `sessionStorage`, and it is deleted when the provider redirects back. State and nonce are checked, and the identity token's issuer, audience and expiry are validated.
The UI never sends a tenant id. The tenant comes from the credential (`GET /v1/me`). The header shows the active tenant badge. The tenant switcher lists several tenants only when the host passes a membership list and a select action. `rest-api-v1.yaml` has neither today, so the header shows the badge only.
## Generated API client
`src/api/generated/` is generated from `docs/contracts/rest-api-v1.yaml`. Do not edit it.
```
npm run generate:api    # rewrites src/api/generated/schema.ts and operations.ts
```
`schema.ts` holds the types (openapi-typescript). `operations.ts` has one typed function per operationId, with path, query and body arguments checked against the contract. `src/api/dpeClient.ts` calls them for every operation in the contract and keeps `req` only for the list endpoints the contract lacks (marked as assumptions in `DpeClient`). A test fails when the checked-in files differ from the contract, so run the script after any contract change.
## Themes

The theme follows the OS setting until the user picks one with the header toggle. The choice is stored in the browser. Animation and transitions are off under `prefers-reduced-motion`.

## Quality budgets and follow-ups for WS10

- Storybook and Lighthouse CI are not added (heavy dependencies and a browser requirement).
- The 2 s first meaningful paint budget is not measured yet. `check:bundle` is the stand-in.
- Follow-up for WS10: add Lighthouse CI and visual regression for both themes in CI.
