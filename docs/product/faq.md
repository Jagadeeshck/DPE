# Frequently asked questions

**Is DPE open source?** No. DPE is proprietary software of KJC InfoTech Limited. See `LICENSE` and `NOTICE`.

**Which version is this?** Release v0.1.0-pilot. The `VERSION` file is `0.1.0-alpha.1`, which is valid for image tags and
Python packaging. `0.1.0-pilot` is the release name only.

**Which clouds work?** AWS is the pilot cloud. Azure and GCP adapters are Preview. VMware, IBM Cloud and Oracle Cloud are not
available yet. A provider shows **Preview** until it has been validated on a real account, and AWS flips to validated
after you pass the [validation checklist](../pilot/validation-checklist.md) in a sandbox account.

**Does DPE create my cloud account?** No. You supply a customer-owned account and a role DPE can assume.

**Can an agent apply or destroy?** No. Agents read, generate and validate. Apply and destroy run in the worker only after
an approved plan.

**Where is my Terraform state?** By default in a bucket and lock table in your own account (`tenant_account`), created by
the bootstrap module ([state-bootstrap](../pilot/state-bootstrap.md)).

**Why does plan return `409 state_backend_not_active`?** The environment's state backend is not verified. Verify it, and make
sure a worker (`python -m dpe_worker`) is running, because verification runs there.

**Why does creating an account return `409 connection_not_active`?** Verify the connection first.

**Which platforms can I install on?** Kubernetes with Helm, a single host with docker-compose, and VMs on Ubuntu 24.04 or
RHEL 9 with Python 3.11 or later. Ubuntu 22.04 ships Python 3.10 and is not supported.

**Which observability backend is used?** Elasticsearch and Kibana 9.6 or later, used directly. For the pilot DPE can bundle a
single node with a 30-day Elastic trial license, or you point it at your own endpoints (`DPE_ELASTICSEARCH_URL`,
`DPE_KIBANA_URL`). Versions below 9.6 report `unsupported_version`. DataObs comes later.

**Why are the quality, lineage and pipeline pages empty?** They need DataObs. With `DPE_OBSERVABILITY_BACKEND` at
`elasticsearch`, `GET /v1/observability/status` reports those capabilities as false and the console shows a notice.

**What happens when the trial license ends?** The bundled cluster falls back to Basic. Alerting, SLO and anomaly detection
turn off.

**How do users sign in?** Per tenant: native local accounts (argon2id, TOTP optional, set up from the Profile page), your OIDC provider, JWT service
accounts, or API tokens. Role-mapping rules decide the role.

**A user signed in through OIDC but cannot see my tenant in the switcher.** Nothing creates a platform user at first OIDC
sign-in yet, so the switcher lists only the active tenant. See [known-limitations.md](known-limitations.md).

**Is an account locked after too many wrong passwords?** No. Each failure adds a growing delay (up to 15 minutes for one
address, 30 seconds for the account), so an attacker cannot lock the real user out.
**Why was I signed out after my role changed?** A role, realm, user or key change revokes the affected sessions. Sign in again.
**Can I see another tenant's data?** No. The tenant comes from your credential. Another tenant's resource returns 404, the same
as an id that does not exist. A request that names a different tenant returns 403.

**How do I reset an admin who lost their authenticator?** On the host: `python -m dpe_api.auth_cli reset-mfa`.

**Where are secrets kept?** Only as references. DPE stores and returns no raw secret and redacts logs.

**How do I back up DPE?** Back up the PostgreSQL database and your Terraform state. See
[../operations/runbooks.md](../operations/runbooks.md).

**How do I upgrade?** Back up, then run `alembic -c migrations/alembic.ini upgrade head` before starting new API and workers.
Migrations are forward-only.

**Where do I report a problem?** Give your administrator the run id, the audit event id and the redacted log. Never include a
secret value. Security issues follow `SECURITY.md`.

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
