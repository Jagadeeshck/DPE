# ADR 0004: Authentication realms

- **Status:** Accepted for v0.1.0-pilot
- **Deciders:** DPE architecture, KJC InfoTech Limited

## Context

The first multi-tenant design mapped one OIDC issuer per tenant, plus static tokens. Customers need local accounts for
break-glass and for sites without an identity provider, JWT service accounts for automation, and several identity
providers in one tenant. Each of these has to resolve to exactly one tenant without trusting anything in the request.

## Decision

Each tenant has an ordered chain of realms, modelled on Elasticsearch, and the platform has its own chain for
operators.

- Realm types: `native` (local accounts with argon2id and TOTP optional, required by tenant policy and for operators), `oidc` (customer identity provider) and
  `jwt` (service accounts). Hashed static API tokens stay in the chain.
- Sign-in finds the tenant first (`GET /v1/auth/discover`), then runs only that tenant's realms. A bearer token is routed
  by its (issuer, audience) pair, which is unique across all tenants. The tenant claim comes from the realm record,
  never from the request.
- A realm that recognises a credential and rejects it ends the chain. An unrecognised credential gets the generic 401.
- Role mapping rules turn identity facts into a role. The highest match wins, and no match means no access. Local
  roles are bound to the identity of the native realm, so an external token cannot impersonate a local admin.
- Native login issues short-lived DPE-signed tokens and rotating refresh tokens. The signing key is a secret reference
  and is published at `GET /v1/auth/jwks`.
- Existing tenant OIDC settings are migrated into realms and rules (migrations 0009 and 0010).

## Consequences

- One mechanism covers local, OIDC and service-account sign-in, and tenant derivation stays credential-only.
- Per-process state (address rate limit, TOTP replay guard, key caches) is multiplied by the number of API replicas. The
  failure counter and lockout are persisted, so guessing stays bounded.
- First start needs a bootstrap destination for one-time passwords, or the bootstrap waits.

## Hardening (task 22.11)
Added before the pilot, without changing the decision above:
- MFA is required on every request and refresh for enrolled users, policy roles and operators (401 `mfa_required`).
- Sessions are revoked on role, realm, native-login, user or key changes.
- Failed sign-ins cause progressive delays, not a hard lockout, so a stranger cannot lock out a real user.
- `DPE_TRUSTED_PROXIES` controls which peers may set the client address.
- Outbound IdP fetches share one total deadline (`DPE_AUTH_FETCH_DEADLINE_SECONDS`).
- The bootstrap is atomic.
See [security.md](../security.md#authentication-realms), the [tenancy contract](../../contracts/tenancy.md) invariant 14,
and the design document section "Authentication realms".

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
