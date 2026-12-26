# Single-host install with docker-compose

This guide installs DPE on one Linux host with Docker Compose v2.20 or later. It uses the same four images and the same
Alembic migrations as the Helm chart. PostgreSQL is external by default. A bundled PostgreSQL exists for evaluation only.

Files: `deploy/compose/docker-compose.yml`, `deploy/compose/.env.example`, `deploy/compose/smoke.sh`.
The `docker-compose.yml` at the repository root is for local development and is unchanged.

## Images

| Image | Purpose |
|---|---|
| `dpe-api` | Control plane. Also runs the one-shot `migrations` service. |
| `dpe-frontend` | Static console on unprivileged nginx (port 8080). Proxies `/api/` to the API. |
| `dpe-worker` | Job worker with a pinned Terraform binary (checksum verified at build). |
| `dpe-scheduled-worker` | Access grants, revokes, sweeps, incident clearance and, with `DPE_NIGHTSHIFT_ENABLED=true`, Night_Shift triage and handovers. |

Tags are `<version>` and `<version>-<short git sha>`, for example `0.1.0-alpha.1` and `0.1.0-alpha.1-f94a9b241c5f`. `latest` is never used.
Build and tag them with `scripts/build_images.sh` (set `REGISTRY=` and `PUSH=true` to publish). The images carry the
labels `org.opencontainers.image.vendor=KJC InfoTech Limited` and `org.opencontainers.image.licenses=LicenseRef-Proprietary`.

All containers run as a non-root user with a read-only root filesystem, all capabilities dropped and
`no-new-privileges`. The worker writes only to the `dpe-work` volume and `/tmp`.

### Sign-in

The compose file passes these settings from `.env` to the DPE containers (all are optional):

| Setting | Meaning |
|---|---|
| `DPE_AUTH_ISSUER` | The https URL users reach. Setting it turns native sign-in on and runs the first-start bootstrap of `admin` and `platform-admin`. |
| `DPE_AUTH_SECRET_BACKEND` | `local-file` (default here: 0600 files on the `dpe-auth` volume, no cloud secret manager) or `aws-secretsmanager`. |
| `DPE_AUTH_SIGNING_KEY_REF` | Reference to the RSA signing key. Empty with `local-file`: the API creates the key on first start. |
| `DPE_AUTH_ACCESS_TTL_SECONDS`, `DPE_AUTH_REFRESH_TTL_SECONDS`, `DPE_AUTH_KEY_OVERLAP_SECONDS`, `DPE_AUTH_FETCH_DEADLINE_SECONDS`, `DPE_AUTH_SESSION_CACHE_SECONDS` | Timing settings. Empty keeps the defaults. |
| `DPE_BOOTSTRAP_ADMIN_SECRET_REF`, `DPE_BOOTSTRAP_PLATFORM_SECRET_REF`, `DPE_BOOTSTRAP_DIR` | Where the one-time passwords go: a secret reference each, or files in the directory (default `/var/lib/dpe/auth/bootstrap` on the `dpe-auth` volume; only the paths are logged). |
| `DPE_TRUSTED_PROXIES` | See the trusted proxies section below. |
| `DPE_NIGHTSHIFT_ENABLED`, `DPE_NIGHTSHIFT_TICK_SECONDS` | See Night_Shift below. |

The `dpe-auth` volume is mounted by the `api` container only. It holds the signing key and TOTP seeds, so back it up with the
database: without it, every session and TOTP enrolment ends. After the first start with `DPE_AUTH_ISSUER` set, read the one-time
passwords (they expire after 24 hours; do not paste them into logs or tickets):
`docker compose exec api sh -c 'cat /var/lib/dpe/auth/bootstrap/*.password'`.

MFA is optional for tenant users, admins included. A user sets it up or removes it on the console's Profile page. A tenant can
require it for roles with the tenant setting `mfa_policy` (`{"required_roles": ["admin"]}`, empty by default). Platform
operators always need it.

### Night_Shift

Night_Shift is off by default. To turn it on, set `DPE_NIGHTSHIFT_ENABLED=true` and, optionally,
`DPE_NIGHTSHIFT_TICK_SECONDS` (default 60, minimum 10) in `.env`, then recreate the `scheduled-worker` and `worker`
containers. The scheduled worker triages incidents and writes handover reports. It queues runbook actions as normal
jobs, and the `worker` container runs them after checking the standing approval again. Each tenant opts in with
the tenant setting `night_shift` (see [../operations/runbooks.md](../operations/runbooks.md#night_shift)).

## Requirements

- Docker Engine with Compose v2.20 or later.
- The four images, either in your registry or built locally with `scripts/build_images.sh`.
- An external PostgreSQL 16 database and a role that can run the migrations (or use the evaluation profile).

## Install

```sh
cd deploy/compose
cp .env.example .env
chmod 600 .env
$EDITOR .env      # set DPE_IMAGE_TAG, DPE_IMAGE_REGISTRY, DPE_DATABASE_URL and the API credentials
docker compose up -d --wait
```

`up` starts the `migrations` service first. It runs `alembic upgrade head` once and exits. The API, workers and frontend
start only after it finishes successfully. If it fails, read `docker compose logs migrations`; nothing else starts.

Check the result:

```sh
curl -fsS http://127.0.0.1:8000/healthz     # {"status":"ok"}
curl -fsS http://127.0.0.1:8000/readyz      # database reachable and migrations at head
```

The console is on `http://<host>:8080/`. Put a TLS-terminating reverse proxy in front of it for anything beyond an
evaluation. The API port is published on `127.0.0.1` only; change `DPE_API_BIND` if you need it elsewhere.

`.env` holds the database URL, which contains a password. Keep it out of version control (it is git-ignored) and
restrict it to the operator. The container environment is visible to anyone who can run `docker inspect`; for stricter
handling, inject the URL from your secret manager when running `docker compose up`.

### Evaluation profile (bundled PostgreSQL)

```sh
# in .env
POSTGRES_PASSWORD=<generated value>
DPE_DATABASE_URL=postgresql://dpe:${POSTGRES_PASSWORD}@postgres:5432/dpe
docker compose --profile evaluation up -d --wait
```

The bundled database has one container, no backups and no replication. Do not use it for production data.

## Upgrade

1. Back up the database (`pg_dump` or your provider's snapshot). Migrations are forward only.
2. Set the new `DPE_IMAGE_TAG` in `.env` and pull: `docker compose pull` (skip when images are local).
3. `docker compose up -d --wait`. Compose re-runs `migrations`, then recreates the changed services.
4. Verify `/readyz` returns 200.

## Rollback

1. Set `DPE_IMAGE_TAG` back to the previous tag in `.env`.
2. If the new release added no migration, `docker compose up -d --wait` is enough.
3. If it did add one, `/readyz` in the old image reports `not_at_head` (it compares the database revision with the
   revision shipped in the image) and the old API stays not ready. Restore the pre-upgrade database backup first, then
   start the old tag. Do not run `alembic downgrade` on a database that holds audit data.
4. Verify `/readyz` returns 200.

## Smoke test

`deploy/compose/smoke.sh` starts the stack with the evaluation profile and throwaway credentials, checks `/healthz` and
`/readyz` on the API and through the frontend proxy, and removes everything afterwards. CI runs it after building the
images (`.github/workflows/packaging.yml`).

## Stop and remove

```sh
docker compose down            # keeps volumes
docker compose down -v         # also deletes the work volume and the bundled evaluation database
```

## Pilot: bundled Elasticsearch and Kibana 9.6 (not for production)
The `bundled-elastic` profile adds a single-node Elasticsearch and Kibana 9.6 for the pilot. Production uses your own
endpoints: set `DPE_ELASTICSEARCH_URL`, `DPE_KIBANA_URL` and an API key in `.env` (mode `external`, the default).
```sh
cd deploy/compose
docker compose --env-file .env --env-file bundled-elastic.env --profile bundled-elastic up -d --wait
```
- `bundled-elastic.env` (checked in, no secrets) points the DPE services at the bundled stack. Without it the services stay in
  `external` mode.
- Official Elastic images only (`docker.elastic.co`, 9.6.0), pinned by tag and digest, never rebuilt.
- `elastic-setup` generates the CA, certificates and every password into volumes (0400 files). `elastic-bootstrap` sets the
  `kibana_system` password and creates the DPE API key into the `dpe-elastic-creds` volume, which the API and workers mount
  read-only. No credential is in the compose file or `.env`.
- **Trial license:** set `DPE_ELASTIC_START_TRIAL=true` to start Elastic's 30-day trial (once per cluster, Elastic's trial terms).
  `elastic-bootstrap` logs `STARTING 30-DAY ELASTIC TRIAL LICENSE`. The default is off.
- Elasticsearch listens inside the compose network only. Kibana is published on `127.0.0.1:${DPE_KIBANA_PORT:-5601}`.
  Memory limits: `DPE_ES_MEM_LIMIT` (2g), `DPE_ES_HEAP` (1g), `DPE_KIBANA_MEM_LIMIT` (1536m).
- The Linux host needs `vm.max_map_count >= 1048576` (`sysctl -w vm.max_map_count=1048576`, persist it in `/etc/sysctl.d`).
- Check it with `deploy/compose/smoke-elastic.sh` (pulls the images, needs about 4 GB of free memory).
- **Credentials:** the elastic password and API key live in the `dpe-es-secrets` and `dpe-elastic-creds` volumes. Read the elastic password
  without logging it: `docker run --rm -v <project>_dpe-es-secrets:/s:ro busybox cat /s/elastic-password`, piped straight into your
  password manager. Never `echo` it, paste it into a ticket or keep it in shell history. The volume name carries the compose project prefix.
- **TLS CA:** the generated CA is `ca.crt` in the `dpe-elastic-creds` volume. DPE reads it through `DPE_ELASTICSEARCH_CA_BUNDLE`.
  For your own CA in external mode, mount it and set the same variable.
- **External mode (production):** do not use the profile or `bundled-elastic.env`. Set `DPE_ELASTICSEARCH_MODE=external`,
  `DPE_ELASTICSEARCH_URL`, `DPE_KIBANA_URL`, `DPE_ELASTICSEARCH_CA_BUNDLE` (if private CA) and the API key file or env var. The DPE
  settings are the same as in bundled mode.
- **License renewal:** the trial runs 30 days and cannot be restarted on the same cluster. To continue, connect a production
  cluster that has a subscription (external mode), or let the cluster fall back to the free Basic license. On Basic, alerting,
  SLO and anomaly detection turn off and `GET /v1/observability/status` shows why in `capability_reasons`. Stored data stays.
- **Kibana signal token (initial creation):** each tenant needs a token that Kibana's alert webhook sends to DPE. With bundled
  Elasticsearch DPE reads it from a Docker secret file (backend `platform-file`, `DPE_PLATFORM_SECRETS_DIR=/run/secrets`).
  Create the source file once, owned by the container user and `0400` (Docker file secrets keep the host file's permissions,
  and DPE refuses a file readable by group or others):
  `sudo python -m dpe_obs.signal_token_cli create --tenant <id> --target file --root ./secrets --layout flat --uid 10001`
  Then set `DPE_KIBANA_SIGNAL_TOKEN_FILE=./secrets/tenants.<id>.kibana-signal-token` (and `DPE_SIGNAL_TOKEN_TENANT_ID=<id>` when it
  is not the default tenant) in `.env` and recreate the stack. The compose file has one such secret, for one tenant. Without
  it, default alert rules are skipped.
- **Kibana signal token (rotation):** run the command again with `--rotate`, recreate the `api` and `worker` containers, then run
  `python -m dpe_obs.setup_cli --tenant-id <id> --rules` (needs `DPE_PUBLIC_URL`). Until then Kibana sends the old token and DPE returns 401.
- **License table:** the capability table (`alerting`, `slo` and `anomaly` need an active trial, platinum or enterprise license) is strict on purpose for the pilot. It is to be confirmed against Elastic's subscription matrix before production.

## Trusted proxies and sign-in rate limits

The sign-in endpoints are rate limited per client address, and each account also slows down after failed sign-ins
(the delay does not depend on the address). The API sees the `dpe-frontend` container as its peer, so set
`DPE_TRUSTED_PROXIES` in `.env` (the compose file passes it to the API) to the addresses of the proxies in front of
it. The API believes `X-Forwarded-For` only from those addresses.

- Compose network only: `DPE_TRUSTED_PROXIES=172.16.0.0/12` (the default Docker bridge ranges; check
  `docker network inspect` for your network).
- With a TLS reverse proxy in front of `dpe-frontend` (Caddy, Traefik, Nginx on the host), add its address as seen by the
  frontend container, for example the Docker gateway: `DPE_TRUSTED_PROXIES=172.16.0.0/12,192.168.0.0/16`. The proxy must
  send `X-Forwarded-For` (all of them do by default).
- Empty (the default): the socket peer is counted, so every client shares one bucket.

Recreate the `api` container after changing `.env`.
