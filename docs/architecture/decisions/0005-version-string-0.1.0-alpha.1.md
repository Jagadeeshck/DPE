# ADR 0005: The version string is 0.1.0-alpha.1

- **Status:** Accepted for v0.1.0-pilot
- **Deciders:** DPE architecture, KJC InfoTech Limited

## Context

The pilot release is called v0.1.0-pilot. That name is not valid for every consumer: `0.1.0-pilot` is not a valid
Python package version, and image tags and Helm chart versions need valid semver.

## Decision

- The `VERSION` file holds `0.1.0-alpha.1`. It is valid semver for image tags and for the Helm chart, and Python
  packaging reads it as `0.1.0a1`.
- `v0.1.0-pilot` is the release name only. It appears in release notes and documentation and never in `VERSION` or
  package metadata.
- Image tags are `<version>` and `<version>-<short git sha>`. `latest` is never used.
- Only the release-preparation workflow edits `VERSION`, the changelog and the release notes.

## Consequences

- Images, chart and Python packages agree on one version string.
- Documentation must name both: "v0.1.0-pilot (version 0.1.0-alpha.1)".
- A later release can drop the pre-release suffix without changing the scheme.

See the [release notes](../../release/0.1.0-pilot.md).

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
