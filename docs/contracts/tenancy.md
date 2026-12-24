# Tenancy Contract

- **Version:** 1.5.0
- **Producer:** WS1 (`src/dpe_api/`)
- **Consumers:** all workstreams
- **Requirements:** 1, 2, 16.7

## Interface

```python
class Role(str, Enum):
    viewer = "viewer"; builder = "builder"; approver = "approver"; admin = "admin"

class TenantStatus(str, Enum):
    active = "active"; suspended = "suspended"

@dataclass(frozen=True)
class TenantContext:
    tenant_id: str
    user_id: str
    role: Role
    tenant_status: TenantStatus

class Authenticator(Protocol):
    def authenticate(self, authorization: str | None) -> TenantContext: ...
```

Module: `dpe.tenancy` (base package, so store, worker, providers and API can import it without circular imports).
Added in 1.1.0: `ActorType` (`user`, `agent`, `system`) and `TenantContext.actor_type` (default `user`), used for audit.
The default tenant id is `dpe.tenancy.DEFAULT_TENANT_ID`.

Implementations: `OidcAuthenticator` (JWT validated against the tenant issuer, group claims mapped to roles), `TokenAuthenticator` (static tokens stored hashed). Legacy `DPE_API_TOKEN` and `DPE_API_USERS` map to a default tenant.

FastAPI dependencies: `tenant_ctx` (the only source of tenant identity), `require(permission)`, `require_write`.

## Invariants

1. The tenant context comes only from the credential. Routes never read `tenant_id` from a body, query or header as an authority. A path or body `tenant_id` that differs from the context returns 403.
2. Missing, malformed, expired or unknown credentials return 401 with no detail about which check failed. No tenant data is returned.
3. Role permissions follow one static role-to-permission matrix. `approve` needs role approver or admin. When the tenant setting `separation_of_duties` is on, the approver MUST differ from `requested_by`.
4. A suspended tenant gets 403 `tenant_suspended` for every non-GET method. GET remains allowed.
5. A resource of another tenant returns 404 with a body identical to a missing resource.
6. IdP group mapping yields the highest-privilege mapped role. No mapped group means no access.
7. Derived keys are injective per tenant:
   - working directory `/work/{tenant}/{project}/{environment}/{run}`
   - state key `tenants/{tenant}/projects/{project}/envs/{environment}`
   - DataObs index pattern `dataobs-{tenant}-*`
   - Kibana space per tenant
   No derived key for one triple is a prefix of the key of another.
8. Resource attributes on telemetry are `dpe.tenant`, `dpe.project`, `dpe.environment`, `dpe.component`.
9. Every audit event carries the tenant id and the actor from the context.
10. Where no tenant is configured, the platform runs with one default tenant.
11. OIDC bearer: the API accepts only the **access token**, and its `aud` must equal the tenant setting `oidc_audience` (a tenant without one is refused). An ID token is never a bearer: a token that carries a `nonce` claim, or whose `token_use` or `typ` is `id` or `id_token`, returns 401. The console sends the access token (`VITE_DPE_OIDC_BEARER=access_token`).
12. Tenant selection: `GET /v1/me` lists `memberships` (`tenant_id`, `name`, `role`, `tenant_status`, `oidc_issuer`, `oidc_client_id`) read from the platform repository for the credential's user (matched by user id, then by IdP subject). The active tenant is always listed first. No route accepts a tenant id to choose scope. Switching tenant means signing in again at that tenant's issuer, which yields a new credential.

13. Suspended tenants and access grants: the worker still removes expired, unreviewed or revoke-requested platform permissions and records one audit event per grant. The grant rows cannot be written while the tenant is suspended, so they show their old state until the first sweep after reinstatement.
14. Authentication realms: each tenant has an ordered realm chain and the platform has its own chain. The tenant of a bearer token comes from the realm record bound to its (issuer, audience), never from the request. That pair is unique across the oidc and jwt realms of all tenants; a clash returns a generic 409 that does not name the other tenant. A realm that recognises and rejects a credential ends the chain. A platform token is never accepted by `tenant_ctx` and a tenant token is never accepted on platform routes. Role mapping rules give the highest matching role, and no match gives no access.
## Permission matrix (v1)

| Permission | viewer | builder | approver | admin |
|---|---|---|---|---|
| read | yes | yes | yes | yes |
| write (blueprints, plan, access request, incident analysis) | no | yes | yes | yes |
| approve (apply, destroy, access requests, standing approvals) | no | no | yes | yes |
| admin (users, connections, accounts, policies, governance profiles, integrations, break-glass) | no | no | no | yes |

## Change rules

See `README.md` common rules. Additionally:

- Adding a role or permission is minor only if the existing matrix cells stay unchanged.
- Any change that grants a role more access than before needs approval from the security reviewer in CODEOWNERS and is recorded in the change log.
- Changing a derived key format is major, because it moves state and data.

## Change log

- 1.0.0: initial version.
- 1.1.0: module location `dpe.tenancy`; `ActorType` and `TenantContext.actor_type`.
- 1.2.0: legacy `DPE_API_TOKEN`/`DPE_API_USERS` map to the default tenant; platform operator is role `admin` in the default tenant; `tenant_ctx` rejects a query `tenant_id` that differs from the context with 403; OIDC tenant lookup by `oidc_issuer` and `idp_group_roles` in tenant settings.
- 1.3.0: invariants 11 and 12: access-token-only OIDC bearer with `aud == oidc_audience`, and `memberships` on `GET /v1/me` for tenant selection.
- 1.4.0: invariant 13: suspended-tenant access sweep and the row catch-up after reinstatement.
- 1.5.0: invariant 14: the tenant of a bearer token comes from the authentication realm bound to its (issuer, audience), and that pair is unique across all tenants (generic 409, no other tenant named). Tenants have an ordered realm chain (`native`, `oidc`, `jwt`) and a separate platform chain whose tokens are never accepted by `tenant_ctx`. Role mapping rules give the highest matching role and no match means no access (`idp_group_roles` is migrated into them). Native login policy `native_login` in tenant settings.
