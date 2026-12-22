# Contributing to DPE

Thank you for your interest in contributing to the **Data Platforms Engine**! This document explains how to get set up, the branching strategy, and what to expect from the review process.

DPE is proprietary software owned by KJC InfoTech Limited (see `LICENSE`). Contributions are accepted only from people authorized by KJC InfoTech Limited, and all contributed work becomes the property of KJC InfoTech Limited. Viewing the source does not grant a right to use it. New dependencies must carry a license on the approved allowlist and be recorded in `THIRD_PARTY_LICENSES.md`.

## Table of contents

- [Development setup](#development-setup)
- [Branching strategy](#branching-strategy)
- [Commit messages](#commit-messages)
- [Submitting a pull request](#submitting-a-pull-request)
- [Code standards](#code-standards)
- [Infrastructure changes](#infrastructure-changes)

---

## Development setup

```bash
# 1. Clone and create a virtual environment
git clone https://github.com/Jagadeeshck/DPE.git
cd DPE
python -m venv .venv
source .venv/bin/activate

# 2. Install all dependencies
pip install -r requirements.txt -r requirements-dev.txt

# 3. Run the test suite
PYTHONPATH=src pytest -q

# 4. (Frontend) install Node dependencies
cd frontend && npm install
```

---

## Branching strategy

| Branch | Purpose | Protected |
|--------|---------|----------|
| `main` | Production-ready code. Auto-deploys to production after approval. | ✅ Yes |
| `dev` | Integration branch. Auto-deploys to staging. | ✅ Yes |
| `feature/<issue-number>-short-description` | New features and bug fixes | No |
| `hotfix/<issue-number>-short-description` | Urgent production fixes | No |

Always branch off `dev` for new work. Target `dev` in your pull request. Only `dev → main` merges trigger production deployments.

---

## Commit messages

This project follows [Conventional Commits](https://www.conventionalcommits.org/):

```
<type>(<scope>): <short summary>

[optional body]
[optional footer]
```

Types: `feat`, `fix`, `chore`, `docs`, `test`, `ci`, `refactor`, `perf`, `build`.

Examples:
```
feat(terraform/aws): add ElastiCache Redis module
fix(ansible/kafka): correct JVM heap size template variable
ci: add dependabot for GitHub Actions
docs: update configuration.md with secret_ref examples
```

---

## Submitting a pull request

1. Create a branch from `dev`: `git checkout -b feature/123-add-redis-module`
2. Make your changes and add tests
3. Run the full test suite locally: `pytest -q`
4. Run linting: `ruff check src/ tests/` and `terraform fmt -recursive`
5. Push and open a PR targeting `dev`
6. Fill in the PR template — all checklist items must be addressed
7. Ensure all CI checks pass before requesting review
8. At least **1 approving review** is required before merge

---

## Code standards

### Python
- Follow [PEP 8](https://peps.python.org/pep-0008/)
- Use `ruff` for linting (`ruff check src/ tests/`)
- Type hints on all public functions
- Tests live in `tests/` and mirror the `src/` structure
- No hard-coded credentials — use `secret_ref` or environment variables (see `docs/configuration.md`)

### Terraform
- Run `terraform fmt -recursive` before committing
- Run `terraform validate` for each provider module
- Use variable descriptions for every `variable` block
- Tag all resources with `project`, `environment`, and `managed_by = "terraform"`

### Shell scripts
- All scripts in `scripts/` must pass `shellcheck`
- Use `set -euo pipefail` at the top of every script

### Ansible
- All playbooks must pass `ansible-lint`
- Use `become: true` only where strictly necessary

---

## Infrastructure changes

Any change to files under `terraform/`, `ansible/`, or `puppet/` requires:

1. A passing `terraform plan` output attached to the PR (or visible in CI)
2. Confirmation that no unintended resource destruction is planned
3. Review by a maintainer familiar with the target cloud provider

Production infrastructure changes are deployed only via the CD pipeline after explicit human approval in the `production` GitHub Environment.
