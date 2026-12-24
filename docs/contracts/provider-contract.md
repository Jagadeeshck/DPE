# Provider Contract

- **Version:** 1.1.0
- **Producer:** WS1 (registry, `src/dpe_providers/registry.py`), WS4/WS5/WS6 (adapters)
- **Consumers:** WS1, WS3 (worker renders through adapters), WS10 (conformance suite)
- **Requirements:** 5, 6, 16.7

## Interface

```python
class ComponentType(str, Enum):
    streaming = "streaming"; rdbms = "rdbms"; search = "search"
    object_storage = "object_storage"; compute = "compute"; observability = "observability"

@dataclass(frozen=True)
class Capability:
    component: ComponentType
    modes: frozenset[str]            # e.g. {"managed","self_managed","serverless"}

class ProviderAdapter(Protocol):
    provider_id: str
    contract_version: str            # "1.0.0" for this document
    def capabilities(self) -> list[Capability]: ...
    def validate(self, component: ComponentSpec) -> list[ValidationError]: ...
    def render(self, blueprint: Blueprint, ctx: RenderContext) -> RenderedArtifacts: ...
    def check_connection(self, conn: ConnectionRef, resolver: SecretResolver) -> ConnectionCheck: ...
    def backend_config(self, ctx: RenderContext) -> dict: ...

@dataclass(frozen=True)
class ProviderInfo:
    provider_id: str
    contract_version: str
    capabilities: tuple[Capability, ...]
    validated: bool = False          # since 1.1.0
class ProviderRegistry:
    def register(self, adapter: ProviderAdapter) -> None: ...
    def get(self, provider_id: str) -> ProviderAdapter: ...
    def list(self) -> list[ProviderInfo]: ...
```

`RenderedArtifacts` holds `tfvars`, a module path, config management inputs, and a tag map. `RenderContext` always carries `tenant_id`, `project_id`, `environment_id`.

Terraform layout per provider: `terraform/{provider}/modules/{component}` plus a thin root module composed from the Blueprint.

## Invariants

1. `provider_id` is unique in the registry. Registering a duplicate id fails.
2. An adapter MUST declare every component and mode it can render in `capabilities()`. `validate` returns an error naming the component and provider for any undeclared component or mode.
3. `render` MUST apply the tag map `{dpe_tenant, dpe_project, dpe_environment}` to every taggable resource.
4. `render` output MUST NOT contain secret values. Secrets appear only as `SecretRef` values.
5. Default network placement is private. Public exposure requires an explicit component setting that the policy engine can see.
6. `render` is deterministic for equal inputs.
7. `render` and `validate` perform no network calls. Only `check_connection` may reach a cloud API, and it uses the resolver.
8. An adapter receives credentials for one account only per job.
9. `contract_version` MUST be a version this registry supports. The registry rejects an adapter with an unsupported major version.

`validated` is true only after the adapter was exercised end to end on a real account. A registry reads it from an optional `validated` attribute on the adapter; an adapter without the attribute is `false`. The console shows a Preview badge while it is false. Every shipped adapter is `false` until its validation is done.

## Conformance suite

`tests/provider_contract/`, parametrized over the registry (owner WS10). It checks capability declaration, schema validation of every component, render tagging, private-network defaults from `terraform show -json` of a mock-credential plan, and secret-free outputs. A new adapter is accepted only when the suite passes for it.

## Change rules

See `README.md` common rules. Additionally:

- Adding a `ComponentType` or a method with a default implementation is minor.
- Adding a required method, or changing `RenderContext` required fields, is major. All adapters must move in the same release train.
- Adapter workstreams must pin the `contract_version` they implement.

## Change log

- 1.0.0: initial version.
- 1.1.0 (additive): `ProviderInfo.validated` (default `false`), read from an optional adapter attribute. Adapters need no change.
- 1.0.0 (note): the default private-by-default conformance check is a static HCL scan of modules and blueprint. The `terraform show -json` plan check is opt-in (`DPE_CONFORMANCE_TF_PLAN=1`) because provider data sources call the cloud API even with mock credentials. A `terraform test` with `mock_provider` is a follow-up.
