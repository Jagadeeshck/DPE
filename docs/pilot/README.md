# DPE AWS pilot kit (v0.1.0-pilot)

This kit takes you from an empty AWS sandbox account to a first governed deployment and a clean teardown. You run
every step that touches a real account. DPE agents never apply or destroy.

| Document | Purpose |
|---|---|
| [prerequisites.md](prerequisites.md) | What you must have before you start, including the IAM role and policies |
| [state-bootstrap.md](state-bootstrap.md) | Create the Terraform state bucket and lock table in the tenant account |
| [guide.md](guide.md) | Step by step: connect, verify, plan, approve, apply, observe, destroy |
| [runbook-rollback-teardown.md](runbook-rollback-teardown.md) | Rollback, teardown and cleanup of leftovers |
| [validation-checklist.md](validation-checklist.md) | Pass or fail checklist for sign-in, isolation, governance, apply, observability, drift and audit |

Example files are in `examples/pilot/aws/`:

- `blueprint.json`: object storage plus one PostgreSQL instance, private networking.
- `bootstrap.tfvars.example`: variables for the state bootstrap module.
- `iam/trust-policy.json` and `iam/permissions-policy.json`: the role DPE assumes.

Scope of the pilot: AWS is the pilot cloud. Observability uses Elasticsearch and Kibana 9.6 directly, bundled for the pilot or your own cluster (DataObs comes
later). Use a sandbox account, never production. Azure, GCP, VMware, IBM Cloud and Oracle Cloud follow after the pilot
in that order. See [../release/0.1.0-pilot.md](../release/0.1.0-pilot.md).

Placeholders in angle brackets (`<TENANT_ID>`, `<AWS_ACCOUNT_ID>`) are yours to fill in. Never commit real account ids,
keys or secret values.

---

*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
