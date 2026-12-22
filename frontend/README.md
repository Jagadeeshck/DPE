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

## Themes

The theme follows the OS setting until the user picks one with the header toggle. The choice is stored in the browser. Animation and transitions are off under `prefers-reduced-motion`.

## Quality budgets and follow-ups for WS10

- Storybook and Lighthouse CI are not added (heavy dependencies and a browser requirement).
- The 2 s first meaningful paint budget is not measured yet. `check:bundle` is the stand-in.
- Follow-up for WS10: add Lighthouse CI and visual regression for both themes in CI.
