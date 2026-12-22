---
name: add-tenant-scoped-endpoint
description: Add a tenant-scoped REST endpoint to the DPE control plane API using TenantContext, require(permission), repository for_tenant, an audit event and a cross-tenant isolation property test. Use when adding or changing routes under src/dpe_api/.
---

# Add a tenant-scoped API endpoint

Owned paths: `src/dpe_api/`. Repository code lives in `src/dpe_store/` (Store workstream); if you need a new repo method or table, finish `write-db-migration` and the repository change first.

## Rules
- Routes get tenant identity only from the `tenant_ctx` dependency (`TenantContext`: `tenant_id`, `user_id`, `role`, `tenant_status`). Never read `tenant_id` from the body, query or path to select data. If a supplied `tenant_id` differs from the context, return 403.
- Every route declares a permission with `require("<permission>")`. Permission `approve` needs role approver or admin; when `separation_of_duties` is on, also compare `requested_by`.
- Non-GET routes use `require_write`, which returns 403 for a suspended tenant.
- Data access goes through `repo.for_tenant(ctx)`. A record owned by another tenant returns `None`, and the route returns 404, identical to a missing id.
- Never return, log or audit a secret value. Accept `SecretRef`s only.

## Steps

1. **Contract.** Add the route, request and response models to `docs/contracts/rest-api-v1.yaml` (OpenAPI) in the version-bumped contract. The Frontend consumes this file.
2. **Models.** Add Pydantic request and response models in `src/dpe_api/`. Do not include `tenant_id` as an input field.
3. **Route** under `/v1/...`:
   ```python
   @router.post("/v1/things", status_code=201)
   def create_thing(body: ThingIn,
                    ctx: TenantContext = Depends(tenant_ctx),
                    _: None = Depends(require("thing:write")),
                    repo: Repository = Depends(get_repo)):
       t = repo.for_tenant(ctx)
       thing = t.things.create(body)
       t.audit.append(AuditEvent(tenant_id=ctx.tenant_id, actor_type="user",
                                 actor_id=ctx.user_id, action="thing.create",
                                 resource_type="thing", resource_id=thing.id,
                                 ts=utcnow(), metadata={}))
       return thing
   ```
   Reads use `require("thing:read")` and return 404 when `t.things.get(id)` is `None`.
4. **Permission matrix.** Add the new permission to the static role-to-permission matrix (viewer, builder, approver, admin) with the least role that needs it.
5. **Audit.** Every mutation appends exactly one `AuditEvent` (actor, action, resource, tenant, timestamp) through `t.audit.append`. Audit repository has append and list only.
6. **Quota and usage.** If the route consumes a metered resource, record `Usage` and check the tenant's quota.
7. **Errors.** 401 without detail on bad credentials; 403 for permission, tenant mismatch or suspension; 404 for missing or foreign ids; 422 for invalid payloads.
8. **Tests** (use `InMemoryRepository`; add a Postgres case if RLS is involved):
   - Unit: success path, 403 for a role below the required permission, 403 for a suspended tenant on writes, 403 when a body `tenant_id` differs from the context, 404 for unknown id.
   - Unit: exactly one audit event after a mutation.
   - **Property test (Hypothesis) for cross-tenant isolation:** generate two distinct tenants A and B and a resource owned by A. B's get returns a response identical to a request for a non-existent id; B's list contains no resource owned by A. Add your resource type to the existing isolation test parametrization in `tests/` rather than writing a separate harness if one exists.
9. **Docs.** Update `docs/api.md` and CHANGELOG.

## Checklist before opening a PR
- No route reads tenant identity from input.
- `require(...)` and `require_write` present; audit event appended on every mutation.
- Isolation property test covers the new resource.
- OpenAPI contract updated.
