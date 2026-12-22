---
inclusion: fileMatch
fileMatchPattern: ["src/dpe_providers/**", "terraform/**"]
---

# Provider contract

Contract document: `docs/contracts/provider-contract.md` (versioned). Read it first. Do not change an adapter interface without updating the contract.

## Interface

```python
class ProviderAdapter(Protocol):
    provider_id: str
    contract_version: str
    def capabilities(self) -> list[Capability]: ...
    def validate(self, component: ComponentSpec) -> list[ValidationError]: ...
    def render(self, blueprint: Blueprint, ctx: RenderContext) -> RenderedArtifacts: ...
    def check_connection(self, conn: ConnectionRef, resolver: SecretResolver) -> ConnectionCheck: ...
    def backend_config(self, ctx: RenderContext) -> dict: ...
```

Component types: `streaming`, `rdbms`, `search`, `object_storage`, `compute`, `observability`. Adapters are loaded through `ProviderRegistry` keyed by `provider_id`. Adding an adapter must need no change to the control plane or frontend beyond registration.

## Rules

- Declare unsupported components and modes honestly in `capabilities()`. A Blueprint asking for an unsupported one is rejected with an error naming the component and provider. The frontend hides or disables them.
- Terraform layout: one module per component per provider, `terraform/<provider>/modules/<component>`, with a thin root module composed from the Blueprint. Refactoring existing flat `main.tf` files must not change defaults.
- Tag or label every taggable resource with `dpe_tenant`, `dpe_project`, `dpe_environment` from `RenderContext`.
- Networks (virtual network, subnets, security rules) are private by default.
- Azure must reach parity with AWS and GCP, including networking, private endpoints and observability.
- Rendered artifacts and outputs contain no secret values. Credentials come through `SecretResolver` at job time.
- Backend config is produced by `backend_config(ctx)` using the state key `tenants/{tenant}/projects/{project}/envs/{environment}`. Do not hard-code backends.
- Each adapter passes the conformance suite `tests/provider_contract/`: capability declaration, schema validation, tagging, private defaults, secret-free outputs.
- Run `terraform fmt -check` and `terraform validate` for the touched provider. Never apply.
- Only edit the provider you own (see `structure.md`).
