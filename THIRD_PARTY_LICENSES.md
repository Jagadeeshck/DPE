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
| react-router-dom | ^6.26.0 | MIT |

## Frontend development and test

| Package | Version range | License |
|---|---|---|
| typescript | ^5.5.4 | Apache-2.0 |
| vite | ^5.3.5 | MIT |
| @vitejs/plugin-react | ^4.3.1 | MIT |
| vitest | ^2.0.5 | MIT |
| jsdom | ^24.1.1 | MIT |
| @testing-library/react | ^16.0.0 | MIT |
| @testing-library/jest-dom | ^6.4.8 | MIT |
| @testing-library/user-event | ^14.5.2 | MIT |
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
