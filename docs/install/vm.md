# Install DPE on self-managed VMs (no containers)

This mode installs DPE with Ansible and systemd. It targets RHEL 9 or later and Ubuntu 22.04 or later. The role is `ansible/roles/dpe`, the playbook is `ansible/dpe.yml`.

## What gets installed

| Item | Location |
|---|---|
| Release directories, one per version, each with its own Python virtual environment | `/opt/dpe/releases/<version>/` |
| Active release (symlink) and the release before it | `/opt/dpe/current`, `/opt/dpe/previous` |
| Built frontend, served by Nginx with TLS | `/opt/dpe/current/frontend` |
| Settings and secret references (mode 0600, root) | `/etc/dpe/dpe.env` |
| External PostgreSQL connection (mode 0600, root) | `/etc/dpe/database.env` |
| Worker run directories | `/work` (owned by `dpe-worker`) |
| Pinned Terraform or OpenTofu, checksum verified | `/opt/dpe/tools/`, linked at `/usr/local/bin/terraform` |
| systemd units | `dpe-api`, `dpe-worker`, `dpe-scheduled-worker`, plus the one-shot `dpe-migrate` |

Each component runs as its own system user (`dpe-api`, `dpe-worker`, `dpe-sched`) with no login shell and no home directory. The units set `NoNewPrivileges`, `ProtectSystem=strict`, `PrivateTmp`, `ProtectHome`, an empty capability set and `Restart=on-failure`. Only the worker can write to `/work`.

## Prerequisites

- Control machine: Ansible 2.14 or later, the `ansible.posix` collection (`ansible-galaxy collection install -r ansible/roles/dpe/requirements.yml`).
- Target hosts: RHEL 9 or later, or Ubuntu 22.04 or later, with systemd and sudo for the SSH user.
- **Python 3.11 or later on the target.** DPE source uses `datetime.UTC`. RHEL 9 gets `python3.11` from the role. Ubuntu 22.04 ships Python 3.10, so install 3.11 or later yourself (for example from an internal repository) and set `dpe_python_bin`. Ubuntu 24.04 works as is. The role stops if the interpreter is older than 3.11.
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

Variables (for example `group_vars/dpe.yml`). Keep the database URL in Ansible Vault.

```yaml
dpe_version: "0.1.0-alpha.1"
dpe_release_archive: /srv/releases/dpe-release-0.1.0-alpha.1.tar.gz
dpe_frontend_archive: /srv/releases/dpe-frontend-0.1.0-alpha.1.tar.gz
dpe_server_name: dpe.example.com
dpe_database_url: "{{ vault_dpe_database_url }}"   # postgresql://user:pass@db.example.com:5432/dpe
dpe_settings:
  DPE_ELASTICSEARCH_URL: https://es.example.com:9200
  DPE_KIBANA_URL: https://kibana.example.com:5601
  DPE_ELASTICSEARCH_API_KEY_ENV: DPE_ES_API_KEY
  DPE_AWS_SECRETS_READER_ROLE_ARN: arn:aws:iam::<account>:role/dpe-secrets-reader
```

`dpe_settings` holds settings and secret references only. The role refuses names that contain `PASSWORD`, `SECRET`, `KEY`, `TOKEN`, `USERS` or `CREDENTIAL` unless they end in `_REF`, `_ARN`, `_ENV` or `_REGION`, so `DPE_API_USERS` (static tokens) cannot be set here. Use OIDC. It also refuses values that look like credentials (URLs with a password, AWS access key ids, private key blocks, `Bearer` or `Basic` strings) and requires the value of an `*_ENV` setting to be an environment variable name. The database URL is the one value that carries a credential. It goes to its own root-only file `/etc/dpe/database.env` (mode 0600), never to `dpe.env`. This is a known exception to the references-only rule, because the API reads `DPE_DATABASE_URL` directly. Follow-up: support a secret reference or password file for the database connection (needs a change in `src/`, outside this workstream). Use a database login with only the privileges DPE needs. The Terraform archive checksums are pinned in `dpe_iac_sha256`. The amd64 and arm64 Terraform 1.9.8 checksums match the HashiCorp `SHA256SUMS` file. To use OpenTofu, the binary inside the archive is `tofu`, so set all four variables (take the checksums from the `tofu_<version>_SHA256SUMS` file of the release):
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

## Install

```bash
ansible-playbook -i inventory.ini ansible/dpe.yml
```

Order of the run: packages, users, Terraform binary, release directory and virtual environment, configuration files, Nginx, systemd units, **migrations** (one-shot `dpe-migrate`), symlink switch, service restart, then a wait for `/readyz` (the play fails if the new release is not ready). The role reloads systemd but does not restart any DPE service before the migration. If the migration fails, the symlink is not switched and the running services keep the old release.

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

`ansible/roles/dpe/molecule/default` installs the role into an Ubuntu 24.04 systemd container, checks that the three services and Nginx are active, that the migration succeeded, that `/readyz` returns 200 directly and through Nginx over TLS, then upgrades to a second release and rolls back. Run it with `molecule test` from `ansible/roles/dpe` (Docker required). CI runs it in the `vm-install-smoke` job.

## Verification status
The Molecule smoke test runs on Ubuntu 24.04 only. RHEL 9 and Ubuntu 22.04 are **unverified**. For RHEL 9 the role installs `python3.11`, `python3.11-pip` and `libselinux-python3`. Confirm the venv creation and the SELinux step on a RHEL 9 host before relying on it. Rollback also waits for `/readyz`.
