# DPE Contracts

Copyright (c) KJC InfoTech Limited. Proprietary.

Contracts are the only way two workstreams share an interface. A workstream may start implementing against a contract only after version 1 of that contract is merged here (Requirement 16.7).

| Contract | File | Version | Producer (owner) | Consumers |
|---|---|---|---|---|
| Provider contract | `provider-contract.md` | 1.0.0 | WS4, WS5, WS6 (adapters), WS1 (registry) | WS1, WS3, WS10 |
| REST API v1 | `rest-api-v1.yaml` | 1.2.0 | WS1 | WS9, WS10 |
| Repository | `repository.md` | 1.7.0 | WS2 | WS1, WS3, WS7, WS8, WS11 |
| Observability gateway | `observability-gateway.md` | 1.0.0 | WS7 | WS1, WS8, WS9, WS11 |
| Agent protocol | `agent-protocol.md` | 1.1.0 | WS8 | WS1, WS7 |
| Tenancy | `tenancy.md` | 1.1.0 | WS1 | all |
| State backend | `state-backend.md` | 1.2.0 | WS3 | WS1, WS4, WS5, WS6 |
| Governance | `governance.md` | 1.2.0 | WS1 | WS3, WS7, WS9 |
| Connector contract | `connector-contract.md` | 1.0.1 | WS11 | WS1, WS3, WS7, WS9 |

## Common change rules

These rules apply to every contract unless the contract states a stricter rule.

1. Versions use semantic versioning (`MAJOR.MINOR.PATCH`). Each document states its version in the header.
2. **Patch**: wording fixes and clarifications that do not change behavior.
3. **Minor**: backward compatible additions (new optional field, new method with a default, new route, new enum value that consumers may ignore).
4. **Major**: any removal, rename, type change, new required input, or tightened invariant. A major change needs a new document version, a migration note, and a deprecation period of at least one minor release during which both versions are served.
5. A change to a contract is made in its own pull request, before any implementation PR that depends on it (contract-first rule, see `docs/delivery/parallel-workstreams.md`).
6. The producing workstream owner and every consuming workstream owner must approve a contract change (enforced through `.github/CODEOWNERS`).
7. Every contract change adds an entry to the contract's "Change log" section.
8. Invariants marked MUST are backed by a test in the suite named by the contract. A change that weakens an invariant is a major change.

---

*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
