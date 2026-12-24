# ADR 0008: The platform-file secret backend

- **Status:** Accepted for v0.1.0-pilot
- **Deciders:** DPE architecture, KJC InfoTech Limited

## Context

DPE provisions some secrets itself, such as the per-tenant Kibana signal token. Not every install has a cloud secret
manager: a bundled single-host or VM install may have none. Environment variables are not acceptable outside local
development, and the token must stay a reference everywhere in DPE.

## Decision

Add the `platform-file` backend next to `aws-secretsmanager` and `env`. It reads a secret from a file under
`DPE_PLATFORM_SECRETS_DIR`, which can be a mounted Kubernetes Secret, a Docker secret or a systemd credentials
directory.

- The reference name `dpe/tenants/<tenant>/<name>` maps to `<root>/tenants/<tenant>/<name>` (layout `tree`) or
  `<root>/tenants.<tenant>.<name>` (layout `flat`, for systemd credentials that cannot hold a slash). Set
  `DPE_PLATFORM_SECRETS_LAYOUT` to choose.
- Names with `..`, an absolute path, a NUL or a backslash are refused. The real path after symlinks must stay inside
  the real root. The file must be a regular file with no group or world permission bits and at most 4 KiB.
- Failures use fixed text that never includes a value. A name outside the tenant's namespace is a scope error.
- It is for secrets DPE provisions, not for cloud credentials.
- Default for the signal token: `platform-file` when `DPE_ELASTICSEARCH_MODE=bundled`, `aws-secretsmanager` otherwise.

## Consequences

- Installs without a cloud secret manager can still keep the signal token as a reference.
- The operator owns file permissions and rotation of the mounted files.
- Cloud credentials still come from a cloud secret manager or the connection's own mechanism.

See [security.md](../security.md#secrets-are-references).

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
