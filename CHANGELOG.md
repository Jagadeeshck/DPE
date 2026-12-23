# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0-pilot] - Unreleased
Pilot release on AWS, targeted for the first week of January 2027. Release notes: `docs/release/0.1.0-pilot.md`.
### Added
- AWS pilot kit (`docs/pilot/`, `examples/pilot/aws/`): prerequisites with a least-privilege role policy and trust
  policy, state bootstrap steps, an example Blueprint (object storage plus PostgreSQL, private networking), a
  step-by-step guide, a rollback and teardown runbook and a sandbox validation checklist.
- Release documentation: `docs/release/0.1.0-pilot.md`, `docs/security-model.md` and `docs/operations/runbooks.md`.
- README overview of the pilot, the three install modes (Kubernetes with Helm, docker-compose, self-managed VMs) and
  links to the new documents.
### Changed
- Release name `v0.1.0-pilot`; package and image version `0.1.0-alpha.1` (Python reads it as `0.1.0a1`). Azure, GCP, live Snowflake, live ServiceNow and DataObs views are preview.

## [0.1.0] - Unreleased

### Changed
- License changed from MIT to a proprietary license. DPE is now proprietary software owned by
  KJC InfoTech Limited, aligned with DataObs. Added `NOTICE` and `THIRD_PARTY_LICENSES.md`, and declared
  the license and owner in `pyproject.toml` and `frontend/package.json`.
  Copies of earlier versions received under the MIT license keep that license. Legal counsel should
  confirm the change before the next public release.

### Added
- Tenant selection and SSO bearer (REST API v1.4.0, tenancy 1.3.0, repository 1.7.1): `GET /v1/me` lists `memberships`,
  the header tenant switcher re-runs the OIDC flow against the chosen tenant's issuer and client id, the API accepts
  only OIDC access tokens with `aud == oidc_audience` and rejects ID tokens, and `.env.example` lists `VITE_DPE_OIDC_*`.
- Access request lifecycle for external platforms (REST API v1.2.0, connector contract 1.0.1): connector catalog and
  integrations, access requests with policy evaluation, tenant approver and data owner approvals, separation of duties,
  governed Snowflake grant job with plan preview and plan-bound check, platform resource registration, revoke, expiry,
  scheduled access reviews, production write rule (default deny), rejection notifications and signed connector plugin
  install (`src/dpe_api/access/`).
- Incident intake and remediation (REST API v1.2.0): signed DataObs incident webhook (HMAC from a per-tenant
  SecretRef, 401 and a security audit event on a bad signature), incident list and detail, analysis and remediation
  proposals, remediation selection as a normal blueprint change and plan run linked to the incident, clearance after
  the observation window, day-2 changes (scale, config change, upgrade, destroy) and notification channels with
  SecretRefs (`src/dpe_api/incidents/`).
- Provider contract, `ProviderRegistry`, conformance suite and AWS, GCP and Azure adapters (`src/dpe_providers/`),
  per-component Terraform modules with tenant tags, blueprint roots and state bootstrap modules. Azure gains a VNet,
  NSGs, private DNS and private endpoints.
- Multi-cloud Terraform foundations for AWS, GCP, and Azure provider modules.
- FastAPI control-plane API with project, validation, policy, deployment, and audit endpoints.
- Frontend Vite/React guided platform builder MVP with API and mock modes.
- Shared deployment runner and config validation library under `src/dpe`.
- Ansible, Puppet, and script-based configuration-management options.
- Initial CI/CD workflows, tests, and security checks.
