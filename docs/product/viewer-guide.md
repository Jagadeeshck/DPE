# Viewer guide
For users with the **viewer** role. You can read, and you cannot change anything. The API rejects writes from your role even
if you call it directly.

## What you can see
- **Home** (Command center): environments and recent runs, health summary, open incidents, pending approvals, topology.
- **Monitor**: resource inventory, a page per resource, and streams. Data is limited to your tenant.
- **Incidents**: the list, each incident's timeline, analysis and remediation proposals.
- **Run page**: status and redacted logs of a plan, apply or destroy.
- **Connectors**: the catalog, requests and grants you are allowed to see.
- **Delivery** and **SRE**: read-only views of pipeline runs, DORA metrics, security findings, SLOs and handover reports. See
  [known-limitations.md](known-limitations.md) for the limits.
Menu entries for Build, Approvals, Governance and Admin are hidden. Opening one by address shows "Not permitted".

## Signing in
Use the sign-in page. Your tenant is found from your email domain or the tenant slug. Depending on how your admin set it up
you sign in with your company identity provider or with a local account. Access tokens last 15 minutes by default and
refresh while you work. If your role is wrong, ask your tenant admin to check the role-mapping rules. A user with no
matching rule has no access.

## Tips
- Time-range and refresh controls apply to the Monitor pages.
- A **Preview** badge means a cloud provider or integration has not been validated on a real account yet.
- Pages for data quality, lineage and pipelines show a notice in this release. They need the DataObs backend.
- The theme, the command palette and the About dialog (version and copyright) are in the header.
- To report a problem, give your admin the run id or incident id and the time. Never include a password or key.

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
