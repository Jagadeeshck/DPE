---
name: add-connector
description: Add a new External_Platform Connector (for example Databricks, BigQuery or Redshift) to DPE following the Connector contract and the Snowflake connector pattern. Use when working under src/dpe_connectors/ or connector-contract.md.
---

# Add a Connector

A connector manages governed access to a platform the tenant already owns. It does not provision infrastructure (that is a `ProviderAdapter`). Owned paths: `src/dpe_connectors/<platform>/`, `docs/contracts/connector-contract.md`.

## Steps

1. **Read the contract** `docs/contracts/connector-contract.md` and the Snowflake connector in `src/dpe_connectors/snowflake/` as the reference. If the contract must change, bump its version and get review first.
2. **Create** `src/dpe_connectors/<platform>/connector.py`.
3. **Implement the `Connector` protocol:**
   - `platform_id` (lowercase, unique) and `contract_version`.
   - `capabilities() -> ConnectorCapabilities`: access modes (`read`, `write`), scope types (for example database, schema, table, warehouse), auth methods (key-pair, OAuth).
   - `verify(admin_ref, resolver) -> ConnectorCheck`: resolve the admin credential through `SecretResolver` using a `SecretRef`; check that it can manage roles and grants and has no more privilege than needed. Never store passwords.
   - `plan_grant(req) -> GrantPlan`: pure and deterministic. Return the exact statements or API calls so the approval screen can preview them. Every permission must lie inside the request's approved `Access_Mode` and `Access_Scope`.
   - `apply_grant(plan, admin_ref, resolver) -> GrantResult`: execute the plan, set the expiry, and return the identifiers needed to revoke.
   - `revoke_grant(grant, admin_ref, resolver)`: remove grants and the dedicated role or identity.
   - `health(grant) -> HealthStatus` and `usage_telemetry(grant, since) -> list[UsageEvent]`.
4. **Follow the Snowflake pattern for the grant model:**
   - One dedicated role per Access_Request named `DPE_<tenant>_<request>` (adapt to the platform's naming rules).
   - Read mode: usage and select only. Write mode adds insert, update, delete only when requested and approved.
   - Never generate ownership, account-admin or grant-management privileges.
   - Map the role to a service identity bound to the tenant; set an expiry.
   - Support the platform's private connectivity as configuration.
   - `usage_telemetry` reads the platform's usage views filtered by the DPE role and sends them to DataObs under the tenant.
5. **Keep statements secret-free.** The `GrantPlan` and everything stored in `statements_ref` or audit events must contain no credentials. Redact through the shared `Redactor`.
6. **Register** the connector with `ConnectorRegistry.register(...)` where Snowflake is registered. `get(platform_id)` must return the same object and `list()` exactly the registered connectors.
7. **Add the catalog entry** (platform id, access modes, scope types, optional data owner) so the console and approval flow know about it.
8. **Tests** (no live platform needed; use a fake client for the platform API, not for the logic under test):
   - Unit: `plan_grant` for read and write requests lists the expected statements.
   - Property (Hypothesis): for any request, every permission in the plan is within the approved mode and scope; a read request never yields a write privilege; no forbidden privilege appears.
   - Property: registry round trip.
   - Failure case: unresolvable or under-privileged admin credential gives `connector_unavailable`.
9. **Plugin packaging (optional).** A third-party connector ships as a plugin with `manifest.json` (id, version, platform id, contract version, capabilities, permissions, entry point, hash) and a detached signature. Install must verify the signature and the manifest schema, and reject permissions outside the allowed set. Plugins run in the worker sandbox only.
10. **Audit.** The request, approvals, grant statements and revocation each create an `AuditEvent` through the tenant repository.

## Checklist before opening a PR
- Contract version matches; registry and catalog updated.
- Grant plan properties pass; no secret in any output.
- Only owned paths changed.
