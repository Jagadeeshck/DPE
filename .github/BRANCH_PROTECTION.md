# Branch protection for `main` and `poc`

Configure these settings in GitHub (Settings, Branches) for both branches. They cannot be set from a file.

- Require a pull request before merging.
- Require review from Code Owners. `.github/CODEOWNERS` maps each path to its workstream team, so a change that
  touches another workstream's paths needs that workstream's approval (cross-workstream review).
- Create the teams listed in `CODEOWNERS` (`@KJC-InfoTech/ws-*`) first, or replace the handles.
- Require status checks to pass: `lint`, `test`, `frontend`, `tenant-isolation`, `provider-contract`,
  `connector-contract`, `license-check`, `security`, `iac-validate`, `docker-build`.
- Require branches to be up to date before merging. Disallow force pushes and deletions.

## CI environment

The `test` job starts PostgreSQL 16 and Elasticsearch 9.6 service containers and sets `DPE_TEST_POSTGRES_URL` and
`DPE_TEST_ELASTICSEARCH_URL`. Integration suites must skip when these variables are unset. Credentials in the
workflow are throwaway values for ephemeral containers.

## License check

`scripts/check_licenses.py` fails on licenses outside MIT, BSD, Apache-2.0, ISC, MPL-2.0, PSF and
LicenseRef-Proprietary. GPL development tools are allowed only through `DEV_TOOL_EXCEPTIONS` in that script.
