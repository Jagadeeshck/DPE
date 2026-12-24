# ADR 0009: Python 3.11 is the minimum, Ubuntu 22.04 is not supported

- **Status:** Accepted for v0.1.0-pilot
- **Deciders:** DPE architecture, KJC InfoTech Limited

## Context

The first design allowed Python 3.10. The code now uses features from 3.11 (for example `datetime.UTC`), and the
packaging declares `requires-python = ">=3.11"`. Ubuntu 22.04 LTS ships Python 3.10. RHEL 9 provides 3.11 from AppStream,
and Ubuntu 24.04 LTS ships a newer Python.

## Decision

- The minimum Python version for the API, workers and agents is 3.11.
- Supported VM platforms for the pilot are RHEL 9 and compatible, and Ubuntu 24.04 LTS or later.
- Ubuntu 22.04 is not supported in the pilot. The Ansible role stops with a clear message on it, instead of pulling a
  third-party Python repository onto a customer host.
- Container images pin a Python image that meets the minimum, so the host Python matters only in the VM install mode.

## Consequences

- No dependency on PPA or source-built Python on customer hosts.
- Customers on Ubuntu 22.04 must use the container install modes, or move the host.
- The spec text "Python 3.10+" is outdated ([known differences](../known-differences-from-spec.md)).

See [../../install/vm.md](../../install/vm.md) and [deployment.md](../deployment.md).

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
