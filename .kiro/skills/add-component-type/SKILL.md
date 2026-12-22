---
name: add-component-type
description: Add a new Component type (for example a new streaming, database, search or storage kind) to the DPE blueprint model, provider capabilities, Terraform modules and UI. Use when extending ComponentType.
---

# Add a Component type

A Component type touches shared contracts and several workstreams. Do the contract first, then each provider in its own PR.

## Steps

1. **Contract first.** Edit `docs/contracts/provider-contract.md`: add the new value to `ComponentType`, define its spec fields and modes, and bump the contract version. Get the Quality and Delivery code owner to approve before anyone implements against it.
2. **Add the enum value** to `ComponentType` in `src/dpe_providers/` (existing values: `streaming`, `rdbms`, `search`, `object_storage`, `compute`, `observability`). Add the Pydantic spec model for the component and register it in the blueprint schema so `POST /v1/blueprints/validate` accepts it.
3. **Validation rules.** Add constraint checks (sizes, counts, mode compatibility). Return `ValidationError` items; do not raise.
4. **Policy.** Add default policy rules for the type (private network, encryption, no public access). Blocking failures stay blocking.
5. **Per provider** (separate PR per workstream, branch `ws-<n>/<topic>`):
   - Add the capability in `capabilities()` with its supported modes.
   - Handle the type in `validate` and `render`.
   - Add `terraform/<provider>/modules/<component>/` with tenant tags `{dpe_tenant, dpe_project, dpe_environment}` on every taggable resource, private defaults and no secret outputs.
   - Providers that cannot support the type simply do not declare the capability; the API must report it as unsupported for that provider.
6. **Observability.** Add the type to collector resource attributes (`dpe.component`) and, if it has health signals, add a default monitor (see `add-dataobs-monitor`).
7. **Frontend.** Add the type to the component picker and its form in `frontend/` (Frontend workstream, separate PR). Use design system tokens, support light and dark themes.
8. **Tests.**
   - Conformance suite (`tests/provider_contract/`) must pass for every provider that declares the type.
   - Property (Hypothesis): any valid component spec renders with all three tenant tags; any invalid spec yields at least one `ValidationError` and never an exception.
   - Unit: schema accepts a valid example and rejects a missing required field.
11. **Docs and CHANGELOG** updated.

## Checklist before opening a PR
- Contract version bumped and merged first.
- Each provider's conformance run is green.
- No provider claims a capability without a Terraform module.
