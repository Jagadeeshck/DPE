# Console tour
The console is a React single-page application. The left menu shows only the areas your role allows. The server enforces
the same rules. This tour is in text. Screenshots are not included.
A mock mode (`VITE_DPE_USE_MOCK=true`) serves every page from fixtures without an API, for demos and development. Against
a real API every page reads from the control plane. See [known-limitations.md](known-limitations.md) for the pages that
show "no data" or "arrives with DataObs".

| Menu entry | Minimum role | Address |
|---|---|---|
| Home | viewer | `/` |
| Build | builder | `/build` |
| Monitor | viewer | `/monitor` |
| Delivery | viewer | `/delivery` |
| SRE | viewer | `/sre` |
| Incidents | viewer | `/incidents` |
| Connectors | viewer | `/connectors` |
| Approvals | approver | `/approvals` |
| Governance | approver | `/governance` |
| Admin | admin | `/admin` |

## Sign-in
The sign-in page asks who you are, finds your tenant, and offers the realms that tenant enabled: your identity provider, or
a local account with password and, when you set one up or your tenant requires it, a TOTP code. If the tenant name, user name or password is wrong, the page says only "Sign-in failed. Check the tenant, user name and password." Set up or remove the authenticator on the **Profile** page, which shows a QR code and the setup key. Your first local sign-in may force a password change.

## Header and shell
The header holds the tenant switcher (tenants you are a member of), theme choice, a command palette to jump to pages, the
About dialog with version and copyright, and sign out. The footer notice reads the same copyright line as these docs. A
**Preview** badge marks unvalidated providers.

## Home (Command center)
Cards for environments and recent runs, a health summary by resource, open incidents, pending approvals, quick actions and a
topology diagram.

## Build
The wizard: Project, Cloud (with Preview badge), Environment and account, State backend, Components, Requirements, Review
(Blueprint JSON and validation), then Deployment actions (plan, request approval, apply). Run status is on `/runs/:id`
with the plan, cost, policy results and redacted logs.

## Monitor
Resource inventory with health, register existing infrastructure, a page per resource, and streams. Pipelines, quality and
lineage appear only when the backend offers them. With the Elasticsearch backend they show a notice. A license banner appears
when the bundled trial license is in use or has ended.

## Incidents
List and detail pages: status timeline, analysis, remediation proposals with a diff and a select action.

## Connectors
Catalog, request-access wizard, requests and their detail (summary, policy results, approvals, decision, timeline), grants,
access reviews. Plugins (admin) installs signed connector plugins.

## Delivery and SRE
Delivery: deployment state, DORA metrics, pipeline runs, security findings. SRE: SLOs, Alert_Zero metrics, anomaly jobs,
on-call schedules, standing approvals and night-shift handovers. SRE records are stored in PostgreSQL and shared with the worker.

## Approvals
Pending runs and access decisions for approvers.

## Governance
Profiles, change requests with detail (summary, actions, break-glass, evidence bundle), freezes, and drift. The drift page
has no data source yet.

## Admin
Users and roles, Realms, Role mappings, Local users, Connections (and tenant accounts), Policies, Usage (quotas and usage
records), Settings (observability mode, notification note), Audit.

## Not permitted and not found
A page above your role shows "Not permitted" with a link home. Unknown addresses show "Page not found".

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
