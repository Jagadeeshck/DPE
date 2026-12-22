# Security Policy

DPE is proprietary software owned by KJC InfoTech Limited. Security reports are handled by KJC InfoTech Limited.

## Supported versions

| Version / Branch | Supported |
|------------------|-----------|
| `main`           | ✅ Yes     |
| `dev`            | ✅ Yes     |
| Older branches   | ❌ No      |

## Reporting a vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

To report a vulnerability, email the maintainer directly or use
[GitHub's private vulnerability reporting](https://github.com/Jagadeeshck/DPE/security/advisories/new).

Include:
- A description of the vulnerability and its potential impact
- Steps to reproduce
- Any proof-of-concept code (if applicable)
- Your preferred contact method for follow-up

You can expect an initial response within **5 business days**.

## Security controls in this repository

- **Secret scanning** — Gitleaks runs on every push and pull request via CI
- **Dependabot** — automated dependency updates for pip, npm, Terraform, and GitHub Actions
- **Branch protection** — `main` and `dev` require passing CI and at least one review before merge
- **Environment gates** — production deployments require explicit human approval
- **Placeholder credential guard** — CI rejects commits containing the pattern `Chang3me!`
- **No hard-coded secrets** — credentials are passed via environment variables or `secret_ref`; see `docs/configuration.md`

## Out of scope

- Issues in third-party Terraform providers or Ansible collections (report to the upstream project)
- Theoretical vulnerabilities with no demonstrated impact
