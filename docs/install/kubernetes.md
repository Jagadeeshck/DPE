# Kubernetes install with Helm

The chart in `helm/dpe` deploys the API, frontend, worker and scheduled worker against an external PostgreSQL. It
runs the same images and the same Alembic migrations as the single-host install (`docs/install/compose.md`).

## What the chart creates

| Object | Notes |
|---|---|
| Deployments | `api` (2 replicas), `frontend` (2), `worker` (1), `scheduled-worker` (1) |
| Job (Helm hook) | `migrate`, pre-install and pre-upgrade, runs `alembic upgrade head`. Failure stops the release. |
| Services | `api` (8000), `frontend` (80) |
| Ingress | Optional. One host, all paths to the frontend, which proxies `/api/` to the API. |
| NetworkPolicies | Default deny, DNS, PostgreSQL CIDR and port, HTTPS egress, frontend to API only |
| PodDisruptionBudget | API, `minAvailable: 1` |
| ServiceAccount | One shared by the Deployments, plus one for the migration hook. Tokens are not mounted. |

Every pod meets the `restricted` Pod Security Standard: non-root user, `RuntimeDefault` seccomp, no privilege
escalation, all capabilities dropped, read-only root filesystem. Writable paths are `emptyDir` volumes (`/tmp`, and
`/work` for the worker). Label the namespace `pod-security.kubernetes.io/enforce=restricted`.

Probes: the API uses `/healthz` (liveness and startup) and `/readyz` (readiness: database reachable, migrations at head).
The frontend uses `/nginx-health`. The workers use an exec probe on a heartbeat file.

## Install

1. Create the database Secret. It holds the full connection URL and is the only place the password lives:
   ```sh
   kubectl -n dpe create secret generic dpe-db \
     --from-literal=DPE_DATABASE_URL='postgresql://dpe:<password>@db.example.internal:5432/dpe'
   ```
   Source it from your secret manager (External Secrets or the CSI driver) when you can.
2. Optional: a Secret with `DPE_API_TOKEN` and `DPE_API_USERS` for static API tokens (`auth.existingSecret`). Prefer OIDC.
3. Install:
   ```sh
   helm install dpe helm/dpe -n dpe \
     --set database.existingSecret=dpe-db \
     --set images.registry=registry.example.com/dpe \
     --set images.tag=0.1.0-alpha.1 \
     --set networkPolicy.postgres.cidr=<database CIDR> \
     --set ingress.enabled=true --set ingress.host=dpe.example.com --set ingress.className=nginx \
     --set oidc.issuer=https://idp.example.com --set oidc.audience=<audience> --set oidc.clientId=<public client id> \
     --set observabilityBackend=elasticsearch
   ```
4. Verify: `kubectl -n dpe get pods` shows every pod Ready.

## Values worth knowing

| Value | Purpose |
|---|---|
| `images.registry`, `images.tag` | Image source. The tag defaults to the chart `appVersion`. `latest` is never used. |
| `database.existingSecret`, `database.key` | Secret reference for PostgreSQL. Required. |
| `oidc.issuer`, `oidc.audience`, `oidc.clientId` | OIDC settings passed as `DPE_OIDC_ISSUER`, `DPE_OIDC_AUDIENCE`, `DPE_OIDC_CLIENT_ID`. The frontend's own OIDC settings are compiled into the `dpe-frontend` image at build time (`VITE_DPE_OIDC_*` build args). |
| `observabilityBackend` | `elasticsearch` (default) or `dataobs`, passed as `DPE_OBSERVABILITY_BACKEND`. |
| `signIn.*`, `nightShift.*` | Sign-in and Night_Shift settings (see the sections below). |
| `serviceAccount.annotations` | For example a cloud role annotation for the worker's identity. |
| `networkPolicy.*` | Ingress controller namespace labels, PostgreSQL CIDR and port. |

### Sign-in

Values under `signIn` become the sign-in settings of every DPE pod (all optional):

| Value | Environment variable |
|---|---|
| `signIn.issuer` | `DPE_AUTH_ISSUER`. The https URL users reach. Setting it turns native sign-in and the first-start bootstrap on. |
| `signIn.secretBackend` | `DPE_AUTH_SECRET_BACKEND`. `local-file` keeps the signing key and TOTP seeds as 0600 files on `signIn.storage.existingClaim` (no cloud secret manager). Empty means `aws-secretsmanager`. |
| `signIn.signingKeyRef` | `DPE_AUTH_SIGNING_KEY_REF`. Empty with `local-file`: the API creates the key on first start. |
| `signIn.accessTtlSeconds`, `refreshTtlSeconds`, `keyOverlapSeconds`, `fetchDeadlineSeconds`, `sessionCacheSeconds` | The matching `DPE_AUTH_*_SECONDS`. 0 keeps the default. |
| `signIn.bootstrap.adminSecretRef`, `platformSecretRef`, `dir` | `DPE_BOOTSTRAP_ADMIN_SECRET_REF`, `DPE_BOOTSTRAP_PLATFORM_SECRET_REF`, `DPE_BOOTSTRAP_DIR`. With a claim and no references the directory defaults to `/var/lib/dpe/auth/bootstrap`. |
| `signIn.storage.existingClaim` | A PersistentVolumeClaim mounted at `/var/lib/dpe/auth` in the API pods. Create it first. It must be ReadWriteMany while `api.replicaCount` is above 1, and it belongs in your backup, because losing it ends every session and TOTP enrolment. |
| `trustedProxies` | `DPE_TRUSTED_PROXIES` (see below). |

Read the one-time passwords from the bootstrap directory without logging them, for example
`kubectl exec deploy/<release>-dpe-api -- sh -c 'cat /var/lib/dpe/auth/bootstrap/*.password'`. MFA is optional for tenant
users and set up from the console's Profile page. A tenant can require it for roles with the tenant setting `mfa_policy`
(`{"required_roles": ["admin"]}`). Platform operators always need it.

### Night_Shift

Night_Shift is off by default. Turn it on with values:
```yaml
nightShift:
  enabled: true
  tickSeconds: 60   # optional, default 60, minimum 10
```

The `scheduled-worker` triages and writes handover reports. The `worker` runs the queued runbook jobs after checking
the standing approval again. Each tenant opts in with the tenant setting `night_shift`
(see [../operations/runbooks.md](../operations/runbooks.md#night_shift)).

## Upgrade

1. Back up the database.
2. `helm upgrade dpe helm/dpe -n dpe --reuse-values --set images.tag=<new version>`.
3. The pre-upgrade hook runs migrations first. If it fails, the upgrade stops and the running pods keep serving.
4. Verify the pods are Ready.

## Rollback

`helm rollback dpe <revision> -n dpe` restores the previous Deployments. Migrations are forward only. The old API reports
not ready (`/readyz` returns `not_at_head`) when the new release applied a migration, so restore the pre-upgrade database
backup together with the rollback in that case.

## Known limits in this release

- Terraform jobs run as subprocesses inside the worker pod, not as separate Kubernetes Jobs.
- The worker build ships no state-backend storage client, so runs fail preflight with `state_backend_unavailable`
  until WS3 provides one.

## Pilot: bundled Elasticsearch and Kibana 9.6 (not for production)
For the pilot the chart can run a single-node Elasticsearch and Kibana 9.6 next to DPE. Production uses your own
endpoints (`elasticsearch.mode: external`, the default; set `elasticsearch.external.*`).
```sh
helm install dpe helm/dpe -f helm/dpe/values-pilot.yaml --set database.existingSecret=<secret>
```
- `values-pilot.yaml` sets `elasticsearch.mode: bundled`, `elasticsearch.bundled.enabled: true` and
  `elasticsearch.bundled.trial.start: true`. The last one **starts Elastic's 30-day trial license** (once per cluster,
  Elastic's trial terms). The bootstrap Job prints `STARTING 30-DAY ELASTIC TRIAL LICENSE` and the license result in its log.
  Set it to `false` to stay on the basic license. After 30 days the cluster falls back to basic.
- Images are the official `docker.elastic.co` Elasticsearch and Kibana 9.6.0, pinned by tag and digest in `values.yaml`.
  They are never rebuilt.
- Security is on: TLS for HTTP and transport, authentication required, no anonymous access. The chart generates the `elastic`
  and `kibana_system` passwords, the Kibana keys, the CA and the node certificates into Secrets at install, and keeps them on
  upgrade (`lookup`). Nothing is in values. The post-install Job creates the DPE API key and patches it into the
  `<release>-es-api-key` Secret through a Role limited to that one Secret. Read the `elastic` password with
  `kubectl get secret <release>-es-credentials -o jsonpath='{.data.elastic-password}' | base64 -d`.
- `helm uninstall` keeps the credential Secrets and the data volume. Delete both to start clean.
- Elasticsearch needs `vm.max_map_count >= 1048576` on the node. Set it on the nodes. As a documented exception,
  `elasticsearch.bundled.setMaxMapCount: true` adds a privileged init container, which does not meet the `restricted` Pod
  Security Standard for that pod.
- NetworkPolicies allow only DPE pods to reach Elasticsearch 9200 and Kibana 5601. Kibana may also call HTTPS (for the alert webhook to `publicUrl`).
  Open Kibana with `kubectl port-forward svc/<release>-kibana 5601:5601`.
- `publicUrl` (default `https://<ingress.host>` when ingress is on) is the console URL that Kibana alerts call. It must be https.
- **TLS CA:** the generated CA is in the `<release>-es-certs` Secret and in `<release>-es-api-key`. DPE reads it through
  `DPE_ELASTICSEARCH_CA_BUNDLE`. In external mode set `elasticsearch.external.caSecret` (and `caSecretKey`) to a Secret holding your own CA.
- **Sizing:** one node, 2 GiB memory limit and 1 GiB heap for Elasticsearch, 1.5 GiB limit for Kibana, and a data volume of `elasticsearch.bundled.persistence.size` (30Gi). No replicas and no high availability.
- **Credentials without logging:** pipe the `kubectl get secret ... | base64 -d` output into your password manager. Do not run it in a shared terminal log.
- **External mode (production):** `elasticsearch.mode: external` with `elasticsearch.external.url`, `kibanaUrl`, `caSecret` and `apiKeySecret`.
  DPE settings are the same as in bundled mode.
- **License renewal:** the trial runs 30 days and cannot be restarted on the same cluster. Connect a production cluster with a
  subscription (external mode), or let the cluster fall back to the free Basic license. On Basic, alerting, SLO and anomaly
  detection turn off (see `capability_reasons` in `GET /v1/observability/status`). Data stays.
- **Kibana signal token (initial creation):** each tenant needs a token that Kibana's alert webhook sends to DPE. With bundled
  Elasticsearch DPE reads it from a file (backend `platform-file`), not from AWS. Create the Secret before or after install:
  `python -m dpe_obs.signal_token_cli create --tenant <id> --target k8s-secret --namespace <ns> | kubectl apply -f -`
  (run it from any DPE image or checkout; the manifest on stdout is the only place the token appears; for a second tenant
  add its key to the same Secret with `kubectl edit`, or use another `--secret-name`). Then set
  `platformSecrets.existingSecret=dpe-platform-secrets`. The chart mounts it through an init container that copies the file
  into a memory volume as `0400`, owned by the service user, because DPE refuses a secret file readable by group or others.
  Restart the API and worker pods after changing the Secret, then run `python -m dpe_obs.setup_cli --tenant-id <id> --rules`
  from the API pod. Without the Secret, default alert rules are skipped and DPE returns 401 to Kibana's alerts.
- **Kibana signal token (rotation):** run the same command to a new manifest, apply it, restart the pods, then run
  `python -m dpe_obs.setup_cli --tenant-id <id> --rules`. Until then DPE returns 401 to Kibana's alerts.
- **License table:** the capability table (`alerting`, `slo` and `anomaly` need an active trial, platinum or enterprise license) is strict on purpose for the pilot. It is to be confirmed against Elastic's subscription matrix before production.

## Trusted proxies and sign-in rate limits

The sign-in endpoints are rate limited per client address, and each account also slows down after failed sign-ins
(the delay does not depend on the address). Behind the ingress the API sees the frontend pod as its peer, so without
help every client would share one bucket. The API therefore believes `X-Forwarded-For` only when the connection comes
from an address in `DPE_TRUSTED_PROXIES`. The chart exports the value `trustedProxies` as that variable.

- Default: `10.0.0.0/8,172.16.0.0/12,192.168.0.0/16` (the private ranges, which cover the pod network of most clusters).
  The frontend pods and the ingress controller must be inside it.
- Narrow it to your pod CIDR (and the load balancer range if the load balancer connects to pods directly):
  `--set trustedProxies=10.42.0.0/16`.
- Set it to the empty string to count the socket peer only. Then one noisy client can block sign-in for everyone.
- A client cannot spoof its address: the header is ignored unless the peer is a trusted proxy, and the right-most
  address that is not a trusted proxy is used.
