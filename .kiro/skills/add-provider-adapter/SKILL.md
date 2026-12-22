---
name: add-provider-adapter
description: Add a new cloud or infrastructure provider (for example VMware or another cloud) to DPE as a ProviderAdapter with Terraform modules and pass the Provider_Contract conformance suite. Use when registering a provider under src/dpe_providers/ or terraform/<provider>/.
---

# Add a Provider_Adapter

Owned paths: `src/dpe_providers/<provider>/`, `terraform/<provider>/`. Do not edit another provider's paths or the shared contract without bumping its version (see step 1).

## Steps

1. **Read the contract.** Read `docs/contracts/provider-contract.md`. Note `contract_version`. If you need a change to the contract, edit that document first, bump its version, and get the Quality and Delivery code owner to review before implementing against it.
2. **Create the package** `src/dpe_providers/<provider>/` with `adapter.py` and `__init__.py`. Use the same layout as the existing `aws`, `gcp` and `azure` packages.
3. **Implement the `ProviderAdapter` protocol** (all members are required):
   - `provider_id: str` (lowercase, unique) and `contract_version: str` (the version you read in step 1).
   - `capabilities() -> list[Capability]`: one `Capability(component, modes)` per supported `ComponentType` (`streaming`, `rdbms`, `search`, `object_storage`, `compute`, `observability`). Modes are such as `managed`, `self_managed`, `serverless`. Declare only what the Terraform modules really implement.
   - `validate(component) -> list[ValidationError]`: return errors for every unsupported component, mode or invalid field. Never raise for bad input.
   - `render(blueprint, ctx) -> RenderedArtifacts`: return `tfvars`, the module path, config management inputs and the tag map. `ctx` is a `RenderContext` that always carries `tenant_id`, `project_id`, `environment_id`.
   - `check_connection(conn, resolver) -> ConnectionCheck`: resolve credentials only through `SecretResolver`; never read secrets from the environment or blueprint.
   - `backend_config(ctx) -> dict`: state backend block for the environment's `StateBackend`, keyed `tenants/{tenant}/projects/{project}/envs/{environment}`.
4. **Apply tenant tags.** The tag map is `{dpe_tenant, dpe_project, dpe_environment}`. Every taggable resource in every module must receive it.
5. **Write Terraform modules** as `terraform/<provider>/modules/<component>/` (one per declared component) plus a thin root module composed from the Blueprint. Defaults: private networking, encryption at rest, no public endpoints, no secrets in outputs or variables with defaults. Add a bootstrap module for the tenant's state bucket, lock and role if the provider supports tenant-account state.
6. **Register the adapter** in the `ProviderRegistry` where the other adapters are registered (`registry.register(MyAdapter())`).
7. **Run the conformance suite.** `tests/provider_contract/` is parametrized over the registry, so your adapter is picked up automatically. It checks capability declaration, schema validation of every component, render output tagging, private-network defaults from `terraform show -json` of a plan with mock credentials, and secret-free outputs. All checks must pass.
8. **Add provider-specific tests** next to the adapter only for behavior the conformance suite does not cover. Use Hypothesis for properties; for example, `render` output carries all three tags for any valid blueprint.
9. **Validate Terraform:** `terraform fmt -check` and `terraform validate` in each module.
10. **Update docs:** add the provider to `docs/architecture.md` capability tables and the CHANGELOG.

## Checklist before opening a PR
- Branch named `ws-<n>/<topic>`.
- Adapter registered; conformance suite green; `terraform validate` green.
- No secret values in code, tfvars, outputs or logs; gitleaks clean.
- Only files under the owned paths changed.
