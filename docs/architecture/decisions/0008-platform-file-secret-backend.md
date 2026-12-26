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

## Addendum (task 22.15): the `local-file` backend
`platform-file` is read-only, because the operator provisions its files. The sign-in signing key and the TOTP seeds are
written by DPE at run time, so a second backend, `local-file`, covers them. `DPE_AUTH_SECRET_BACKEND=local-file` selects
it and `DPE_AUTH_SECRETS_DIR` is its root, a writable volume that every API replica shares.
- Reads use the same checks as `platform-file` (regular file, no group or world bits, real path inside the root). Writes
  create a 0600 file in a 0700 directory through a temporary file and an atomic rename.
- Names are `dpe/tenants/<owner>/auth/<kind>/<id>`. The signing key's owner is `platform`. Names outside `auth/` are refused.
- With no `DPE_AUTH_SIGNING_KEY_REF`, the first API start creates the signing key file exclusively, so replicas starting
  together end up with one key.
- Stored references carry the backend name only. The seed or key never appears in the database, logs or API responses.
- Backup and rotation of the directory belong to the operator. Losing it ends every session and TOTP enrolment.

## Consequences

- Installs without a cloud secret manager can still keep the signal token as a reference.
- The operator owns file permissions and rotation of the mounted files.
- Cloud credentials still come from a cloud secret manager or the connection's own mechanism.

See [security.md](../security.md#secrets-are-references).

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
