# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
