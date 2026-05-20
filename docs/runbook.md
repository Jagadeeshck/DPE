# DPE Operational Runbook

## Prerequisites

- Python 3.10+
- Node.js 20+
- Docker + Docker Compose
- Terraform 1.6+

## Quick start (clone → configure → deploy)

```bash
git clone https://github.com/Jagadeeshck/DPE.git
cd DPE
cp .env.example .env
cp config/config.example.yaml config/local.yaml
python3 -m pip install -r requirements.txt -r requirements-dev.txt
python3 scripts/deploy.py config/local.yaml --plan-only
```

## Run tests

```bash
PYTHONPATH=src pytest tests/
cd frontend && npm install && npm test
```

## Run locally with Docker Compose

```bash
cp .env.example .env
docker compose up -d
curl http://localhost:8000/health
```

Frontend is served on `http://localhost:5173`.

## Add a new cloud provider module

1. Create `terraform/<provider>/` with `main.tf`, `variables.tf`, and `outputs.tf`.
2. Extend config validation in `src/dpe/config.py` and tfvars mapping in `src/dpe/tfvars.py`.
3. Add provider checks in `.github/workflows/ci.yml` under `iac-validate`.
4. Update `config/config.example.yaml` and `docs/configuration.md` with new fields.

## Contributing

1. Install hooks: `pre-commit install`.
2. Run lint and tests before pushing: `make lint && make test`.
3. Open a PR targeting `poc` with a short summary and validation evidence.
