# Architecture decision records

Each record states the context, the decision and the consequences of a choice already made for v0.1.0-pilot. A record is not edited after the fact. A changed decision gets a new record that supersedes the old one.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-shared-control-plane-with-rls.md) | Shared control plane with row-level security | Accepted |
| [0002](0002-tenant-account-terraform-state.md) | Terraform state in the tenant account, behind a pluggable backend | Accepted |
| [0003](0003-elasticsearch-direct-observability.md) | Elasticsearch-direct observability now, DataObs later | Accepted |
| [0004](0004-authentication-realms.md) | Authentication realms | Accepted |
| [0005](0005-version-string-0.1.0-alpha.1.md) | The version string is 0.1.0-alpha.1 | Accepted |
| [0006](0006-cloud-order.md) | Cloud order: AWS, Azure, GCP, VMware, IBM Cloud, Oracle Cloud | Accepted |
| [0007](0007-kibana-signal-then-pull.md) | Kibana alert path: signal, then pull | Accepted |
| [0008](0008-platform-file-secret-backend.md) | The platform-file secret backend | Accepted |
| [0009](0009-python-3-11-floor.md) | Python 3.11 is the minimum, Ubuntu 22.04 is not supported | Accepted |

Back to the [architecture overview](../overview.md).

---

*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
