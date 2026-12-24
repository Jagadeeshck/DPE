# Pilot prerequisites

Tick every box before starting [guide.md](guide.md).

## 1. AWS sandbox account

- [ ] A dedicated AWS account for the pilot. It must hold no production data and no production workloads.
- [ ] A budget alert on the account (for example 50 USD per month). The pilot Blueprint costs a few dollars a day
      while it runs (one `db.t3.micro` RDS instance, one bucket, one VPC with no NAT gateway).
- [ ] A region chosen for the pilot (the examples use `us-east-1`).
- [ ] Terraform 1.5 or later on the DPE host (or the worker image that ships it).

## 2. IAM role that DPE assumes

DPE never creates accounts and never holds long-lived administrator keys. It acts through one role in the sandbox
account, scoped to the pilot Blueprint.

1. Choose an external id (a random string, treated as a secret) and store it in a secret store DPE can reference.
2. Copy `examples/pilot/aws/iam/trust-policy.json` and replace `<DPE_HOST_PRINCIPAL_ARN>` with the principal that runs
   the DPE worker and `<EXTERNAL_ID>` with your external id.
3. Copy `examples/pilot/aws/iam/permissions-policy.json` and replace `<STATE_BUCKET_NAME>`, `<TENANT_ID>`,
   `<AWS_REGION>`, `<AWS_ACCOUNT_ID>` and `<BLUEPRINT_BUCKET_NAME>`.
4. Create the role and attach the policy:

   ```bash
   aws iam create-role --role-name dpe-pilot-deployer \
     --assume-role-policy-document file://trust-policy.json
   aws iam put-role-policy --role-name dpe-pilot-deployer --policy-name dpe-pilot \
     --policy-document file://permissions-policy.json
   ```

- [ ] Role created with a maximum session duration of one hour.
- [ ] The policy names only the state bucket prefix `tenants/<TENANT_ID>/*`, the lock table, the Blueprint bucket and
      the actions listed. No `iam:*` other than the RDS service-linked role, and no `*:*`.

The policy is sized for the example Blueprint (object storage plus RDS PostgreSQL plus network). If you add components,
widen it deliberately and keep each statement resource-scoped where AWS allows it. If a plan or apply fails with
`AccessDenied`, add only the named action.

### How the pilot worker obtains credentials

The worker resolves the connection's `SecretRef` to a JSON object of environment variables and passes them to the
Terraform process (`JsonEnvCredentialIssuer`). Role assumption inside the worker is not built in this release. For the
pilot:

- [ ] Prepare a JSON value from `aws sts assume-role` mapped to `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
      `AWS_SESSION_TOKEN` and `AWS_DEFAULT_REGION`.
- [ ] Decide where it lives. The API and worker in this build build their `SecretResolver` with no cloud backend, so
      an `aws-secretsmanager` reference resolves only if your deployment injects a backend for it. The built-in
      `env` backend resolves only with `DPE_DEV_MODE=true`, which security rules restrict to local development.
      Confirm the choice with the build owner before the sandbox run and record it in the validation checklist.
- [ ] Session credentials last at most one hour. Refresh the secret before each plan, apply and destroy (see
      [guide.md](guide.md)). Plan to automate this after the pilot.
- [ ] Never paste the JSON into the console, the API, a ticket or a file in the repository. Only the secret name goes
      into DPE.

## 3. OIDC application

- [ ] An OIDC identity provider you control (Entra ID, Okta, Auth0, Keycloak or similar).
- [ ] A public client using authorization code with PKCE and no client secret, redirect URI
      `https://<DPE_CONSOLE_HOST>/auth/callback`.
- [ ] An API audience. The API accepts OIDC **access tokens** whose `aud` equals the tenant's `oidc_audience`. ID tokens
      are rejected.
- [ ] At least four test users in separate roles: one admin, one approver, one builder and one viewer. A second approver
      is useful for the two-approver governance check.
- [ ] Console variables set from `.env.example`: `VITE_DPE_OIDC_AUTHORITY`, `VITE_DPE_OIDC_CLIENT_ID`,
      `VITE_DPE_OIDC_REDIRECT_URI`, `VITE_DPE_OIDC_SCOPE`, `VITE_DPE_OIDC_BEARER=access_token`.

## 4. Elasticsearch and Kibana 9.6

- [ ] Either the **bundled pilot cluster** (no cluster needed: Helm `values-pilot.yaml`, compose profile `bundled-elastic`, or
      Ansible `dpe_elasticsearch_mode: bundled`; see the install guides) or, as the alternative, your own Elasticsearch and
      Kibana at version **9.6 or later** that the DPE host can reach (external mode). A version below 9.6 is reported as
      `unsupported_version`.
- [ ] Bundled only: you accept Elastic's trial terms and set the trial flag yourself. The bundled cluster is for the pilot only.
- [ ] External only: a service credential for DPE with the least privilege needed to manage `dataobs-<tenant>-*` style tenant
      indices and read them. Store it as a `SecretRef`, not in a file.
- [ ] A second, separate tenant (or the validation tenant) to prove isolation in
      [validation-checklist.md](validation-checklist.md).
- [ ] `DPE_OBSERVABILITY_BACKEND=elasticsearch` (the default).

## 5. PostgreSQL for DPE

- [ ] PostgreSQL 16 reachable from the DPE host. This is DPE's own database, not the pilot Blueprint's RDS instance.
- [ ] A database and a login role for DPE, with the connection string kept in a secret, passed as `DPE_DATABASE_URL`.
- [ ] A backup schedule (see [../operations/runbooks.md](../operations/runbooks.md)).
- [ ] Migrations applied to head (`alembic -c migrations/alembic.ini upgrade head`). `GET /readyz` returns ready only
      when they are.

## 6. A DPE host

Pick one install mode and follow its guide:

- [ ] Kubernetes with Helm: [../install/kubernetes.md](../install/kubernetes.md)
- [ ] Single host with docker-compose: [../install/compose.md](../install/compose.md)
- [ ] Self-managed VM without containers (Ansible and systemd): [../install/vm.md](../install/vm.md)

The host needs outbound HTTPS to AWS, your OIDC issuer and Elasticsearch. Put TLS in front of the console and API.

- [ ] `GET /healthz` and `GET /readyz` return 200.
- [ ] `DPE_API_ALLOW_UNAUTHENTICATED_DEV` is `false`.
