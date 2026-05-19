# Continuous Integration (CI)

DPE uses GitHub Actions in `.github/workflows/ci.yml` to validate pull requests and pushes to the `poc` branch.

## Jobs

- **python**
  - Uses Python 3.11.
  - Sets CI-safe env vars:
    - `PYTHONPATH=src`
    - `DPE_RDBMS_PASSWORD=ci-test-password`
    - `DPE_API_TOKEN=ci-admin-token`
    - `DPE_API_ALLOW_UNAUTHENTICATED_DEV=false`
  - Runs:
    - `python -m compileall scripts src tests`
    - `python -m pytest -q`

- **frontend**
  - Runs when `frontend/package.json` exists.
  - Uses Node 20 with npm caching.
  - Runs:
    - `npm ci`
    - `npm test`
    - `npm run build`

- **terraform**
  - Uses `hashicorp/setup-terraform`.
  - Runs formatting check:
    - `terraform fmt -check -recursive`
  - Runs safe initialization and validation per provider directory:
    - `terraform -chdir=terraform/aws init -backend=false`
    - `terraform -chdir=terraform/aws validate`
    - `terraform -chdir=terraform/gcp init -backend=false`
    - `terraform -chdir=terraform/gcp validate`
    - `terraform -chdir=terraform/azure init -backend=false`
    - `terraform -chdir=terraform/azure validate`

- **config-lint**
  - Lints configuration-management artifacts:
    - `ansible-lint ansible/`
    - `puppet-lint puppet/`
    - `shellcheck scripts/*.sh`

- **security**
  - Runs `gitleaks` scanning with repository config.
  - Includes a guard that fails CI if `Chang3me!` appears outside docs/README.

## Local verification commands

Run from repository root:

```bash
python -m compileall scripts src tests
PYTHONPATH=src DPE_RDBMS_PASSWORD=ci-test-password DPE_API_TOKEN=ci-admin-token DPE_API_ALLOW_UNAUTHENTICATED_DEV=false python -m pytest -q

cd frontend
npm ci
npm test
npm run build
cd ..

terraform fmt -check -recursive
terraform -chdir=terraform/aws init -backend=false
terraform -chdir=terraform/aws validate
terraform -chdir=terraform/gcp init -backend=false
terraform -chdir=terraform/gcp validate
terraform -chdir=terraform/azure init -backend=false
terraform -chdir=terraform/azure validate

ansible-lint ansible/
puppet-lint puppet/
shellcheck scripts/*.sh
```

## What CI intentionally does **not** do

- No cloud resources are created.
- `terraform plan` is not run.
- `terraform apply` is never run in CI.
- No cloud credentials are required.

## Future improvements

- Molecule tests for Ansible roles.
- Deeper integration tests (API + orchestrator + persistence).
- Container image scanning (for example Trivy/Grype).
- Release pipeline and signed artifact publishing.
