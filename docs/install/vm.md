# Install DPE on self-managed VMs (no containers)

This mode installs DPE with Ansible and systemd. It targets RHEL 9 (and compatible, such as Rocky Linux 9) and Ubuntu 24.04 LTS. **Ubuntu 22.04 is not supported in the pilot.** Its Python is 3.10 and DPE needs 3.11 (`datetime.UTC`), so the role would need a third-party Python repository. The role stops with a clear message on 22.04. The role is `ansible/roles/dpe`, the playbook is `ansible/dpe.yml`.

## What gets installed

| Item | Location |
|---|---|
| Release directories, one per version, each with its own Python virtual environment | `/opt/dpe/releases/<version>/` |
| Active release (symlink) and the release before it | `/opt/dpe/current`, `/opt/dpe/previous` |
| Built frontend, served by Nginx with TLS | `/opt/dpe/current/frontend` |
| Settings and secret references (mode 0600, root) | `/etc/dpe/dpe.env` |
| Database password, encrypted with `systemd-creds` (mode 0600, root) | `/etc/dpe/credentials/dpe-db-password.cred` |
| Worker run directories | `/work` (owned by `dpe-worker`) |
| Pinned Terraform or OpenTofu, checksum verified | `/opt/dpe/tools/`, linked at `/usr/local/bin/terraform` |
| systemd units | `dpe-api`, `dpe-worker`, `dpe-scheduled-worker`, plus the one-shot `dpe-migrate` |

Each component runs as its own system user (`dpe-api`, `dpe-worker`, `dpe-sched`) with no login shell and no home directory. The units set `NoNewPrivileges`, `ProtectSystem=strict`, `PrivateTmp`, `ProtectHome`, an empty capability set and `Restart=on-failure`. Only the worker can write to `/work`.

## Prerequisites

- Control machine: Ansible 2.14 or later, the `ansible.posix` collection (`ansible-galaxy collection install -r ansible/requirements.yml`).
- Target hosts: RHEL 9 or later, or Ubuntu 24.04 LTS or later, with systemd 250 or later (for `systemd-creds` and `LoadCredentialEncrypted`) and sudo for the SSH user.
- **Python 3.11 or later on the target.** RHEL 9 gets `python3.11` from AppStream through the role. Ubuntu 24.04 ships Python 3.12. The role stops if the interpreter is older than 3.11.
- An external PostgreSQL 14 or later database and login role. Bundled PostgreSQL is not supported. Before the first install, a DBA creates the NOLOGIN roles `dpe_app` and `dpe_platform` and grants both to the DPE login role with `GRANT dpe_app, dpe_platform TO <login> WITH SET TRUE`. The migrations create them only if missing, and the application switches to them with `SET ROLE`. The login role must own the database objects (it runs the migrations).
- An Elasticsearch and Kibana 9.6 or later that you operate. Set `DPE_ELASTICSEARCH_URL` and `DPE_KIBANA_URL` in `dpe_settings`. `dpe_elasticsearch_mode` is `external` (the only value for now).
- A TLS certificate and key on each host at `dpe_tls_cert_file` and `dpe_tls_key_file`.
- Release archives, built on a Linux machine from the release tag:

```bash
tar --exclude='__pycache__' -czf dpe-release-0.1.0-alpha.1.tar.gz src migrations terraform requirements.txt
(cd frontend && npm ci --cache /tmp/dpe-npm-cache && npm run build)
tar -czf dpe-frontend-0.1.0-alpha.1.tar.gz -C frontend/dist .
```

On macOS, set `COPYFILE_DISABLE=1` before `tar` so no `._*` files enter the archive.

## Inventory example

```ini
[dpe]
dpe-1 ansible_host=10.0.0.20

[dpe:vars]
ansible_user=ubuntu
```

Variables (for example `group_vars/dpe.yml`). Keep the database password in Ansible Vault (or a lookup).

```yaml
dpe_version: "0.1.0-alpha.1"
dpe_release_archive: /srv/releases/dpe-release-0.1.0-alpha.1.tar.gz
dpe_frontend_archive: /srv/releases/dpe-frontend-0.1.0-alpha.1.tar.gz
dpe_server_name: dpe.example.com
dpe_database_url: postgresql://dpe@db.example.com:5432/dpe   # no password in the URL
dpe_database_password: "{{ vault_dpe_database_password }}"
dpe_settings:
  DPE_ELASTICSEARCH_URL: https://es.example.com:9200
  DPE_KIBANA_URL: https://kibana.example.com:5601
  DPE_ELASTICSEARCH_API_KEY_ENV: DPE_ES_API_KEY
  DPE_AWS_SECRETS_READER_ROLE_ARN: arn:aws:iam::<account>:role/dpe-secrets-reader
```

`dpe_settings` holds settings and secret references only. The role refuses names that contain `PASSWORD`, `SECRET`, `KEY`, `TOKEN`, `USERS` or `CREDENTIAL` unless they end in `_REF`, `_ARN`, `_ENV` or `_REGION`, so `DPE_API_USERS` (static tokens) cannot be set here. Use OIDC. It also refuses values that look like credentials (URLs with a password, AWS access key ids, private key blocks, `Bearer` or `Basic` strings) and requires the value of an `*_ENV` setting to be an environment variable name. The database URL carries no password. The password is encrypted at rest with `systemd-creds encrypt` (bound to the host key, or the TPM where available) into `/etc/dpe/credentials/dpe-db-password.cred`. Each unit loads it with `LoadCredentialEncrypted=dpe-db-password:...` and sets `DPE_DATABASE_PASSWORD_FILE=%d/dpe-db-password`. systemd exposes the decrypted file only in a private in-memory credentials directory of that service, and DPE builds the connection URL in memory from `DPE_DATABASE_URL` plus that file. If the URL also holds a password, startup fails. The password variable `dpe_database_password` must come from Ansible Vault or a lookup. Tasks that use it set `no_log: true`. Because the credential is bound to the host, re-run the playbook after you rebuild or clone a host. Outside the VM mode, a plain `DPE_DATABASE_URL` with a password still works (compose, Kubernetes, development). Use a database login with only the privileges DPE needs. The Terraform archive checksums are pinned in `dpe_iac_sha256`. The amd64 and arm64 Terraform 1.9.8 checksums match the HashiCorp `SHA256SUMS` file. To use OpenTofu, the binary inside the archive is `tofu`, so set all four variables (take the checksums from the `tofu_<version>_SHA256SUMS` file of the release):
```yaml
dpe_iac_name: tofu
dpe_iac_version: "1.8.5"
dpe_iac_url: "https://github.com/opentofu/opentofu/releases/download/v{{ dpe_iac_version }}/tofu_{{ dpe_iac_version }}_linux_{{ dpe_iac_arch }}.zip"
dpe_iac_sha256:
  amd64: <sha256 of tofu_1.8.5_linux_amd64.zip>
  arm64: <sha256 of tofu_1.8.5_linux_arm64.zip>
```
The role links the binary as `/usr/local/bin/terraform`, which is the name the worker calls.

The full list of settings is in `.env.example`.
Nginx accepts request bodies up to `dpe_nginx_max_body_size` (default 10m). It forwards `/v1`, `/projects`, `/health`, `/healthz` and `/readyz` to the API and serves the console for every other path. When a release adds a new top-level API prefix, update the location regex in `templates/nginx-dpe.conf.j2`, or that path returns the console page instead of the API. The worker runs Terraform with `HOME=/work`, `TF_PLUGIN_CACHE_DIR=/work/.plugin-cache` and `TF_DATA_DIR=/work/.terraform-data`, the only writable paths.

### Sign-in

Role variables become the sign-in settings in `/etc/dpe/dpe.env`:

| Variable | Environment variable |
|---|---|
| `dpe_auth_issuer` | `DPE_AUTH_ISSUER`. The https URL users reach. Empty (default) keeps token sign-in only; set it to turn native sign-in and the first-start bootstrap on. |
| `dpe_auth_secret_backend` | `DPE_AUTH_SECRET_BACKEND`: `local-file` (default: 0600 files under `dpe_auth_secrets_dir`, no cloud secret manager) or `aws-secretsmanager`. |
| `dpe_auth_secrets_dir` | `DPE_AUTH_SECRETS_DIR`, default `/var/lib/dpe-api/auth-secrets` (inside the `dpe-api` state directory). Back it up: losing it ends every session and TOTP enrolment. |
| `dpe_auth_signing_key_ref` | `DPE_AUTH_SIGNING_KEY_REF`. Empty with `local-file`: the API creates the key on first start. |
| `dpe_bootstrap_admin_secret_ref`, `dpe_bootstrap_platform_secret_ref`, `dpe_bootstrap_dir` | `DPE_BOOTSTRAP_*`. Default directory `/var/lib/dpe-api/bootstrap`. |
| `dpe_trusted_proxies` | `DPE_TRUSTED_PROXIES`, default `127.0.0.1,::1` (see below). |
| `dpe_nightshift_enabled`, `dpe_nightshift_tick_seconds` | `DPE_NIGHTSHIFT_*` (see Night_Shift). |

Other `DPE_AUTH_*` timing settings go in `dpe_settings`. After the first start with an issuer, read the one-time passwords as
root (they expire after 24 hours; do not copy them into logs or tickets): `sudo sh -c 'cat /var/lib/dpe-api/bootstrap/*.password'`.
MFA is optional for tenant users and set up from the console's Profile page. A tenant can require it for roles with the
tenant setting `mfa_policy` (`{"required_roles": ["admin"]}`). Platform operators always need it.

### Night_Shift

Night_Shift is off by default. Set `dpe_nightshift_enabled: true` and, optionally, `dpe_nightshift_tick_seconds: 60`
(default 60, minimum 10) and re-run the playbook. `dpe-scheduled-worker` triages and writes handover
reports. `dpe-worker` runs the queued runbook jobs after checking the standing approval again. Each tenant opts in
with the tenant setting `night_shift` (see [../operations/runbooks.md](../operations/runbooks.md#night_shift)).

## Install

```bash
ansible-playbook -i inventory.ini ansible/dpe.yml
```

Order of the run: packages, users, Terraform binary, release directory and virtual environment, configuration files and the encrypted database credential, Nginx, systemd units, **migrations** (one-shot `dpe-migrate`), symlink switch, service restart, then a wait for `/readyz` (the play fails if the new release is not ready). The role reloads systemd but does not restart any DPE service before the migration. If the migration fails, the symlink is not switched and the running services keep the old release.

Check it:

```bash
systemctl status dpe-api dpe-worker dpe-scheduled-worker nginx
curl -k https://dpe.example.com/readyz
```

## Upgrade

Set the new `dpe_version` and the new archives, then run the same playbook. The role installs the new directory next to the old one, runs migrations with the new release, points `previous` at the old release, switches `current`, and restarts the services.

## Rollback

```bash
ansible-playbook -i inventory.ini ansible/dpe.yml -e dpe_action=rollback
# or a specific installed version
ansible-playbook -i inventory.ini ansible/dpe.yml -e dpe_action=rollback -e dpe_rollback_version=0.1.0-alpha.1
```

Rollback switches `current` back and restarts the services. It does not touch the database. **Migrations are forward only and backward compatible for one release**, so the previous release runs against the schema of the current one. Rolling back more than one release, or across a release that notes an incompatible change, needs a database restore from backup. Take a PostgreSQL backup before every upgrade. Old release directories are kept. Remove ones you no longer need with `rm -rf /opt/dpe/releases/<version>` (never the two that `current` and `previous` point to).

## Logs

Everything goes to journald:

```bash
journalctl -u dpe-api -f
journalctl -u dpe-worker -u dpe-scheduled-worker --since "1 hour ago"
journalctl -u dpe-migrate          # last migration run
journalctl -u nginx
```

## Uninstall

This removes DPE from the host. It does not touch the external database or cloud resources created by runs.

```bash
sudo systemctl disable --now dpe-api dpe-worker dpe-scheduled-worker
sudo rm -f /etc/systemd/system/dpe-{api,worker,scheduled-worker,migrate}.service && sudo systemctl daemon-reload
sudo rm -f /etc/nginx/conf.d/dpe.conf && sudo systemctl reload nginx
sudo rm -rf /opt/dpe /etc/dpe /work /var/lib/dpe-api /var/lib/dpe-worker /var/lib/dpe-scheduled
sudo rm -f /usr/local/bin/terraform
sudo userdel dpe-api; sudo userdel dpe-worker; sudo userdel dpe-sched; sudo groupdel dpe
```

`/work` can hold Terraform working files of recent runs. Move it first if you need it.

## Smoke test
`ansible/roles/dpe/molecule/default` installs the role into two systemd containers, Ubuntu 24.04 and Rocky Linux 9. It checks that the three services and Nginx are active, that the migration succeeded, that `/readyz` returns 200 directly and through Nginx over TLS, that no file under `/etc/dpe` or `/etc/systemd/system` contains the database password, and that `terraform version` runs as `dpe-worker`. It then upgrades to a second release and rolls back. Run it with `molecule test` from `ansible/roles/dpe` (Docker required). CI runs it in the `vm-install-smoke` job. The role is linted with `ansible-lint -c roles/dpe/.ansible-lint roles/dpe dpe.yml` from `ansible/`.
## Verification status
See the commit message for the results of the last run. The container test starts services with `runuser` outside systemd hardening for the Terraform check, so it shows the binary and cache paths work, not every sandbox rule on a real provider download. The scenario runs `mount --make-rshared /` in prepare, because Docker mounts `/run` with private propagation, which hides the systemd credentials directory from services. Real hosts use shared propagation and need nothing. SELinux enforcing mode is not exercised in the containers. Confirm the first real `plan` on a RHEL 9 host with SELinux enabled.

## Pilot: bundled Elasticsearch and Kibana 9.6 (not for production)
Set `dpe_elasticsearch_mode: bundled` to let the `dpe_elastic` role install a single-node Elasticsearch and Kibana on the
same host before DPE. Production uses `external` (the default) with your own endpoints in `dpe_settings`.
- The role downloads Elastic's official 9.6.0 `.deb` or `.rpm` from `artifacts.elastic.co` and verifies the pinned sha512
  (`dpe_elastic_package_sha512`). Packages are not re-hosted or rebuilt. Preflight needs 4 GB of memory and 20 GB free under `/var/lib`.
- It sets `vm.max_map_count=1048576` persistently, generates a CA and node certificate with `elasticsearch-certutil`, turns
  on security (TLS, authentication, no anonymous access) and binds both services to localhost.
- Passwords are generated on the host with `elasticsearch-reset-password`. The elastic password, the DPE API key and the CA are
  encrypted with `systemd-creds` under `/etc/dpe/credentials` (like the database password). The DPE units load the key and CA with
  `LoadCredentialEncrypted`. The Kibana password and encryption keys go to the Kibana keystore. Delete the `.cred` files and re-run to rotate.
  On Ubuntu the Elasticsearch package prints an initial elastic password into the apt log; the role replaces it, so treat that log line as void.
- **Trial license:** pass `-e dpe_elastic_start_trial=true` to start Elastic's 30-day trial (once per cluster, Elastic's trial
  terms). The play prints `STARTING 30-DAY ELASTIC TRIAL LICENSE`. The default is `false`.
- In bundled mode do not set `DPE_ELASTICSEARCH_MODE`, `DPE_ELASTICSEARCH_URL`, `DPE_KIBANA_URL` or `DPE_ELASTICSEARCH_CA_BUNDLE` in `dpe_settings`.
  Set `DPE_PUBLIC_URL` (https) there for the Kibana alert webhook.
- **Sizing:** one node on the same host: 4 GB of memory and 20 GB free under `/var/lib` at least, heap `dpe_elastic_heap` (1g by default, at most half of the Elasticsearch memory), `vm.max_map_count=1048576` (set by the role). No replicas and no high availability.
- **TLS CA:** the generated CA is stored encrypted at `/etc/dpe/credentials/dpe-es-ca.cred`. For your own CA in external mode
  set `DPE_ELASTICSEARCH_CA_BUNDLE` in `dpe_settings` to a file path.
- **Reading credentials:** the `.cred` files are decrypted only by systemd for the DPE units. Use `systemd-creds decrypt <file> -`
  piped into your password manager, never into a log.
- **External mode (production):** leave `dpe_elasticsearch_mode: external` and set `DPE_ELASTICSEARCH_URL`, `DPE_KIBANA_URL`,
  `DPE_ELASTICSEARCH_CA_BUNDLE` and the API key file in `dpe_settings`.
- **License renewal:** the trial runs 30 days and cannot be restarted on the same cluster. Connect a production cluster with a
  subscription (external mode), or let the cluster fall back to the free Basic license. On Basic, alerting, SLO and anomaly
  detection turn off (see `capability_reasons` in `GET /v1/observability/status`). Data stays.
- **Kibana signal token (initial creation):** in bundled mode the play creates it once for the tenant in
  `dpe_signal_token_tenant_id` (default tenant by default) with `python -m dpe_obs.signal_token_cli create --target systemd-creds`.
  The token is generated on the host, encrypted with `systemd-creds` into `<config dir>/credentials/tenants.<id>.kibana-signal-token.cred`,
  and loaded by `dpe-api` and `dpe-worker` with `LoadCredentialEncrypted` (`DPE_PLATFORM_SECRETS_DIR` is the unit's credentials
  directory, layout `flat`). It is never an Ansible variable and never in a log. For another tenant run the CLI by hand with
  `--tenant <id> --out <config dir>/credentials/tenants.<id>.kibana-signal-token.cred` and add a matching `LoadCredentialEncrypted` line.
- **Kibana signal token (rotation):** run the CLI with `--rotate` (same `--out`), `systemctl restart dpe-api dpe-worker`, then
  `python -m dpe_obs.setup_cli --tenant-id <id> --rules` as the DPE service user. Until then DPE returns 401 to Kibana's alerts.
- **License table:** the capability table (`alerting`, `slo` and `anomaly` need an active trial, platinum or enterprise license) is strict on purpose for the pilot. It is to be confirmed against Elastic's subscription matrix before production.

## Trusted proxies and sign-in rate limits

The sign-in endpoints are rate limited per client address, and each account also slows down after failed sign-ins
(the delay does not depend on the address). Nginx runs on the same host and sets `X-Forwarded-For`, so the API peer is
`127.0.0.1`. The role sets `dpe_trusted_proxies` (default `127.0.0.1,::1`), so the API believes that header from Nginx
only. If a load balancer sits in front of Nginx, add its address range to `dpe_trusted_proxies`, so that the
client address (the right-most address that is not a trusted proxy) is found. Without the setting the socket peer is
counted and every client shares one bucket.
