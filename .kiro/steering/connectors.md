---
inclusion: fileMatch
fileMatchPattern: "src/dpe_connectors/**"
---

# External platform connectors

A Connector gives tenants governed access to an existing External_Platform (Snowflake first, later Databricks, BigQuery, Redshift and others). It does not provision infrastructure. Contract: `docs/contracts/connector-contract.md`. Follow the Snowflake connector pattern and the `add-connector` skill.

## Contract

Each Connector declares capabilities, supported Access_Modes (`read`, `write`, `read_write`), grant and revoke operations, health checks and telemetry. Connectors register in `ConnectorRegistry`.

## Lifecycle

request, approve, grant, review, revoke. Access_Request names the mode and Access_Scope (databases, schemas, tables, warehouses). Approval creates a time-limited Access_Grant. Scheduled access reviews revoke grants not reviewed by the end of the grace period.

## Rules

- Admin credentials for a platform are stored as Secret_References per tenant. Never log or return them. Grant statements recorded in audit must be secret-free.
- Every record carries `tenant_id`. Cross-tenant lookups look like 404. See `multitenancy.md`.
- Write access on environments flagged production requires `allow_external_write=true` in the tenant's governance profile.
- Grants are always time-limited and revocable. Audit request, approvals, grants and revocations.
- Connector plugins ship `manifest.json` (id, version, platform id, contract version, capabilities, permissions, entry point, hash) and a detached signature. Install verifies the signature, validates the manifest and rejects permissions outside the allowed set. Plugins run in the worker sandbox, never in the API process.
- Connector telemetry flows to DataObs under the tenant's scope.
- Use fakes for external platform APIs in tests. Conformance tests run over every registered connector.
