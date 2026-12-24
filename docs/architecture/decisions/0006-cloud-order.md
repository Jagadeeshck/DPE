# ADR 0006: Cloud order: AWS, Azure, GCP, VMware, IBM Cloud, Oracle Cloud

- **Status:** Accepted for v0.1.0-pilot
- **Deciders:** DPE architecture, KJC InfoTech Limited

## Context

DPE targets several clouds through one Provider_Contract. A small team cannot validate all of them at once, and an
adapter that has never run against a real account should not look finished.

## Decision

Validate one cloud first, then add the others in a fixed order: **AWS** (the pilot cloud), then Azure, GCP, VMware,
IBM Cloud and Oracle Cloud.

- Every cloud sits behind the same `ProviderAdapter` protocol and registry. Adding one is registration plus Terraform
  modules, and it must pass the conformance suite in `tests/provider_contract`.
- `GET /v1/providers` reports `validated` for each adapter. It is `false` until a real-account validation passes, and
  the console shows "Preview". On `poc` every adapter reports `false`. AWS flips after the sandbox checklist in
  [../../pilot/validation-checklist.md](../../pilot/validation-checklist.md).
- Azure and GCP adapters exist and are validated against mocks only. VMware, IBM Cloud and Oracle Cloud have no adapter yet.

## Consequences

- The pilot proves the whole path on one cloud with real isolation and governance.
- Customers on other clouds wait, but they see an honest status instead of an untested adapter.

See the [provider contract](../../contracts/provider-contract.md) and [release notes](../../release/0.1.0-pilot.md).

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
