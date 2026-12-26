# Third-Party Licenses

DPE is proprietary software owned by KJC InfoTech Limited (see `LICENSE`). The third-party components below keep their own licenses.

This list covers **direct** dependencies declared in `pyproject.toml`, `requirements*.txt` and `frontend/package.json`. It was written by hand from upstream license declarations. The CI license check (task 18.3) will regenerate it from installed packages, including transitive dependencies, and fail on licenses outside the approved allowlist. Record every new dependency here when you add it.

## Python runtime

| Package | Version range | License |
|---|---|---|
| PyYAML | >=6.0,<7.0 | MIT |
| fastapi | >=0.110,<1.0 | MIT |
| uvicorn | >=0.27,<1.0 | BSD-3-Clause |
| pydantic | >=2.0,<3.0 | MIT |
| Jinja2 | >=3.1,<4.0 | BSD-3-Clause |
| cryptography | >=42.0,<52.0 | Apache-2.0 OR BSD-3-Clause (Ed25519 verification of connector plugin signatures) |
| SQLAlchemy | >=2.0,<3.0 | MIT (PostgreSQL access for `PostgresRepository`; also required by Alembic) |
| alembic | >=1.13,<2.0 | MIT (forward-only schema migrations in `migrations/`) |
| pg8000 | >=1.31,<2.0 | BSD-3-Clause (PostgreSQL driver for SQLAlchemy, pure Python) |
| PyJWT[crypto] | >=2.8,<3 | MIT |
| argon2-cffi | >=23.1,<26 | MIT (argon2id password hashing for the native authentication realm; argon2-cffi-bindings, MIT, is a transitive dependency) |
| pyotp | >=2.9,<3 | MIT (TOTP for admin multi-factor authentication) |
| boto3 | >=1.34,<2.0 | Apache-2.0 (AWS Secrets Manager backend, STS role assumption, S3/DynamoDB state checks; imported lazily; botocore is a transitive Apache-2.0 dependency) |
| opentelemetry-api | >=1.46,<2.0 | Apache-2.0 (traces, metrics and logs API for control plane telemetry, task 16.2) |
| opentelemetry-sdk | >=1.46,<2.0 | Apache-2.0 (providers, processors and in-memory exporters; also used in tests) |
| opentelemetry-exporter-otlp-proto-http | >=1.46,<2.0 | Apache-2.0 (OTLP/HTTP export to the endpoint in `OTEL_EXPORTER_OTLP_*`; pulls in `protobuf`, BSD-3-Clause, and `requests`, Apache-2.0) |

## Python development and test

| Package | Version range | License |
|---|---|---|
| pytest | >=8.0,<9.0 | MIT |
| pytest-cov | >=5.0,<6.0 | MIT |
| pytest-xdist | >=3.5,<4.0 | MIT |
| hypothesis | >=6.100,<7.0 | MPL-2.0 |
| httpx | >=0.27,<0.29 | BSD-3-Clause |
| ansible-lint | >=24.0,<25.0 | GPL-3.0-only (development tool only, not distributed) |
| pre-commit | >=3.7,<4.0 | MIT |
| flake8 | >=7.0,<8.0 | MIT |
| black | >=24.0,<25.0 | MIT |

## Frontend runtime

| Package | Version range | License |
|---|---|---|
| react | ^18.3.1 | MIT |
| react-dom | ^18.3.1 | MIT |
| react-router | ^7.18.3 | MIT |
| qrcode-generator | ^2.0.4 | MIT (Kazuhiko Arase; draws the MFA enrolment QR code in the browser as SVG, no network call; no dependencies) |

## Frontend development and test

| Package | Version range | License |
|---|---|---|
| typescript | ^5.5.4 | Apache-2.0 |
| vite | ^6.4.6 | MIT |
| @vitejs/plugin-react | ^5.2.0 | MIT |
| vitest | ^4.1.12 | MIT |
| jsdom | ^26.1.0 | MIT |
| @testing-library/react | ^16.3.3 | MIT |
| @testing-library/jest-dom | ^6.9.1 | MIT |
| @testing-library/user-event | ^14.6.1 | MIT |
| axe-core | ^4.10.0 | MPL-2.0 |
| @types/react | ^18.3.3 | MIT |
| @types/react-dom | ^18.3.0 | MIT |
| prettier | ^3.3.3 | MIT |
| openapi-typescript | ^7.13.0 | MIT (build-time generator for `frontend/src/api/generated/schema.ts` from `docs/contracts/rest-api-v1.yaml`; not shipped in the bundle) |
| js-yaml | ^4.3.3 | MIT (reads the contract in `frontend/scripts/generate-api.mjs`; already installed as a dependency of openapi-typescript) |

## Tools invoked, not distributed

| Tool | License |
|---|---|
| Terraform | BUSL-1.1 (OpenTofu, MPL-2.0, is a compatible alternative) |
| Ansible | GPL-3.0-or-later |
| Puppet | Apache-2.0 |
| OpenTelemetry Collector | Apache-2.0 |
| Gitleaks | MIT |
## Bundled pilot observability stack (by reference)
DPE does not contain, rebuild or re-host these components. The install modes pull Elastic's official, unmodified artifacts, pinned by version and digest or sha512, only when the pilot bundled mode is turned on. Production uses customer-supplied endpoints. The default distribution is licensed under the Elastic License 2.0 (ELv2) and Elastic's subscription terms. The pilot starts Elastic's 30-day trial license, once per cluster, when the operator sets the trial flag; afterwards the cluster needs a subscription or falls back to the free Basic license. Nothing in DPE grants rights to these products.
| Component | Version | Pinned artifact | License |
|---|---|---|---|
| Elasticsearch (container) | 9.6.0 | `docker.elastic.co/elasticsearch/elasticsearch:9.6.0@sha256:af6b869f3145a0f58406a780a6a212e50f54ab52f7eee94b402790d45858cb17` | Elastic License 2.0 (trial license while active) |
| Kibana (container) | 9.6.0 | `docker.elastic.co/kibana/kibana:9.6.0@sha256:3f5058edf5156bd99aa0c0fb0dac50a662f46e87b56fbbc64a98aa4b21a1e3d4` | Elastic License 2.0 (trial license while active) |
| Elasticsearch (`.deb`, `.rpm`) | 9.6.0 | `https://artifacts.elastic.co/downloads/elasticsearch/` packages, sha512 pinned in `ansible/roles/dpe_elastic/defaults/main.yml` | Elastic License 2.0 |
| Kibana (`.deb`, `.rpm`) | 9.6.0 | `https://artifacts.elastic.co/downloads/kibana/` packages, sha512 pinned in `ansible/roles/dpe_elastic/defaults/main.yml` | Elastic License 2.0 |
