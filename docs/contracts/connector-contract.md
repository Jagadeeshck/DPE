# Connector Contract

- **Version:** 1.0.0
- **Producer:** WS11 (`src/dpe_connectors/`)
- **Consumers:** WS1 (access request routes and lifecycle), WS3 (grant jobs), WS7 (telemetry), WS9
- **Requirements:** 22, 16.7

## Interface

```python
class Connector(Protocol):
    platform_id: str                 # "snowflake", "databricks", "bigquery", ...
    contract_version: str            # "1.0.0" for this document
    def capabilities(self) -> ConnectorCapabilities: ...        # access modes, scope types, auth methods
    def verify(self, admin_ref: SecretRef, resolver: SecretResolver) -> ConnectorCheck: ...
    def plan_grant(self, req: AccessRequest) -> GrantPlan: ...    # exact statements or API calls, previewable
    def apply_grant(self, plan: GrantPlan, admin_ref: SecretRef, resolver: SecretResolver) -> GrantResult: ...
    def revoke_grant(self, grant: AccessGrant, admin_ref: SecretRef, resolver: SecretResolver) -> None: ...
    def health(self, grant: AccessGrant) -> HealthStatus: ...
    def usage_telemetry(self, grant: AccessGrant, since: datetime) -> list[UsageEvent]: ...

class ConnectorRegistry:
    def register(self, c: Connector) -> None: ...
    def get(self, platform_id: str) -> Connector: ...
    def list(self) -> list[ConnectorInfo]: ...
```

Access request states: `Submitted, PolicyChecked, PendingApproval, Approved, Rejected, Granting, Active, ReviewDue, Expired, Revoked, Failed`. Access modes: `read`, `write`.

### Plugin manifest (`manifest.json`)

```json
{
  "id": "string", "version": "semver", "platform_id": "string",
  "contract_version": "1.0.0",
  "capabilities": ["read", "write"],
  "permissions": ["network:<declared-endpoint>"],
  "entry_point": "module:Class", "hash": "sha256:<hex>"
}
```

A detached signature accompanies the package. Allowed permission set: `network:<declared endpoint>` only. No filesystem access outside the plugin's work directory.

## Invariants

1. A grant is limited to the approved `Access_Mode` and `Access_Scope` and no wider.
2. `plan_grant` is pure and previewable. It returns the exact statements or calls, free of secret values.
3. A grant is created only after approval by a tenant approver and, when the catalog entry defines a data owner, by that data owner too. Otherwise 409 `approvals_incomplete`. The requester cannot approve.
4. Grants are created and revoked through governed worker jobs that append audit events. Connectors never run in the API process.
5. `revoke_grant` removes every permission the connector created, including the role. It is idempotent.
6. Connector credentials are `SecretRef` only. Passwords are never stored. Snowflake uses key-pair or OAuth.
7. Snowflake never generates `OWNERSHIP`, `ACCOUNTADMIN` or `MANAGE GRANTS`. Role name is `DPE_<tenant>_<request>`. Read grants `USAGE` and `SELECT`. Write adds `INSERT`, `UPDATE`, `DELETE` where requested.
8. A connector is usable only by the tenant owning the grant.
9. An active grant registers a `platform_resource` of type `external_platform` so it is monitored.
10. Plugin install requires a valid manifest, a signature verifying against a trusted key, and permissions inside the allowed set. Otherwise 422 `plugin_rejected` naming the failed check.
11. Plugins run in the worker sandbox.
12. `usage_telemetry` is scoped to the tenant's grants and is sent to DataObs under the tenant.
13. Write mode on a production external platform requires `allow_external_write=true` in the governance profile.
14. Failure to resolve the admin credential gives `connector_unavailable`, and the request returns to `Approved` for retry.
15. New connectors register through `ConnectorRegistry` with no change to the Control_Plane or Frontend.

## Conformance suite

`tests/connector_contract/`, parametrized over the registry (owner WS10 runs it, WS11 maintains the connector fixtures).

## Change rules

See `README.md` common rules. Additionally:

- A new optional capability or access mode is minor.
- Changing the allowed plugin permission set or manifest required fields is major and needs security review.
- Connectors pin the `contract_version` they implement.

## Change log

- 1.0.0: initial version.
