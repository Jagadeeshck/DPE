# ADR 0007: Kibana alert path: signal, then pull

- **Status:** Accepted for v0.1.0-pilot
- **Deciders:** DPE architecture, KJC InfoTech Limited

## Context

With Elasticsearch used directly, incidents start from Kibana alert rules. Kibana webhook connectors cannot compute an
HMAC over each request, and DPE's other webhooks require one. A static token over TLS is weaker than a signature, and
whatever arrives in the body of such a request cannot be trusted.

## Decision

An accepted exception to the HMAC rule, limited to `POST /v1/hooks/kibana/alerts`:

- Kibana sends only the rule id, with `X-DPE-Registration` and `X-DPE-Token`. The token is a per-tenant secret with its
  own secret reference, separate from the HMAC registration secret. It is compared in constant time, throttled and
  audited, and it travels over TLS.
- The registration id only finds the tenant. The rule id must carry the tenant prefix.
- DPE treats the request as a signal and pulls the rule's alerts through the tenant-scoped alert source, then creates
  incidents from what it read. A forged or replayed signal can at most cause one harmless re-check.
- The scheduled worker also polls for alerts every `DPE_ALERT_POLL_SECONDS` (minimum 30), so a lost signal does not lose
  an incident.
- Create or rotate the token with `python -m dpe_obs.signal_token_cli`. `DPE_KIBANA_SIGNAL_SECRET_BACKEND` and
  `DPE_KIBANA_SIGNAL_SECRET_TEMPLATE` say where it lives.

## Consequences

- Incident content always comes from DPE's own read of Elasticsearch, never from the webhook body.
- A leaked token allows triggering re-checks for one tenant, and nothing else. Rotation is one command.
- Every other webhook keeps its HMAC signature.

See [security.md](../security.md#webhooks) and [data-flows.md](../data-flows.md#incident-to-remediation).

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
