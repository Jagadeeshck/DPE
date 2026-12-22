---
name: write-db-migration
description: Write a forward-only Alembic migration for the DPE PostgreSQL schema with tenant_id and row-level security on every tenant table. Use when adding or changing tables under migrations/ or src/dpe_store/.
---

# Write a database migration

Owned paths: `migrations/`, `src/dpe_store/`. Postgres is the State_Store; Alembic manages the schema.

## Rules
- **Forward-only.** Do not edit a migration that has been merged. Fix mistakes with a new revision. Do not rely on `downgrade()` in production; if the project convention requires one, it may raise `NotImplementedError`.
- **Backward compatible in steps.** Use expand then contract: add nullable columns or new tables first, deploy code, backfill, then tighten or drop in a later revision.
- **Back up before running** against any shared database.
- Every table except `tenants` has `tenant_id UUID NOT NULL`, an index on `tenant_id`, a foreign key to `tenants(id)`, and an RLS policy.
- `audit_events` is append-only: the API role gets INSERT and SELECT only, no UPDATE or DELETE. Blueprint rows are never updated (unique `(environment_id, version)`).
- No secret values in columns. Store `SecretRef` JSON (backend, name, scope).

## Steps

1. **Create the revision:** `alembic revision -m "<short description>"`. One logical change per revision.
2. **Create or alter the table** in `upgrade()`:
   ```python
   op.create_table(
       "things",
       sa.Column("id", sa.UUID, primary_key=True),
       sa.Column("tenant_id", sa.UUID, sa.ForeignKey("tenants.id"), nullable=False),
       sa.Column("name", sa.Text, nullable=False),
       sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
   )
   op.create_index("ix_things_tenant_id", "things", ["tenant_id"])
   ```
3. **Enable RLS and add the policy** in the same revision:
   ```python
   op.execute("ALTER TABLE things ENABLE ROW LEVEL SECURITY")
   op.execute("ALTER TABLE things FORCE ROW LEVEL SECURITY")
   op.execute("""CREATE POLICY tenant_isolation ON things
       USING (tenant_id = current_setting('app.tenant_id')::uuid)
       WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)""")
   ```
   The repository sets `SET LOCAL app.tenant_id = :id` per transaction, so a missing setting must yield no rows.
4. **Grants.** Grant the API role only what it needs. For append-only tables grant INSERT and SELECT only.
5. **Repository.** Add the repository class in `src/dpe_store/` with a Postgres and an `InMemoryRepository` implementation, exposed through `TenantRepository` and `for_tenant(ctx)`. Repository queries still filter by `tenant_id`; RLS is the second layer.
6. **Contract.** Update `docs/contracts/repository.md` (versioned) if the `Repository` protocol changes, before consumers depend on it.
7. **Tests:**
   - Migration applies on an empty database (`alembic upgrade head`) and on a database at the previous revision.
   - RLS test: with `app.tenant_id` set to tenant A, a query returns no tenant B rows, and an insert with B's `tenant_id` fails. With the setting unset, no rows are visible.
   - Property (Hypothesis) on the repository: for two distinct tenants, B's get of A's record returns `None` and B's list excludes A's records; the same assertions pass for the in-memory and Postgres implementations.
   - For audit tables: UPDATE and DELETE by the API role are denied.
8. **Docs.** Add the table to the data model section of `docs/architecture.md` and note it in CHANGELOG.

## Checklist before opening a PR
- Single new revision; no edits to merged revisions.
- `tenant_id`, index, foreign key and RLS policy (enabled and forced) present.
- Upgrade tested from empty and from previous head; RLS and isolation tests pass.
