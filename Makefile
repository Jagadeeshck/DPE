PYTHON ?= python3
CONFIG ?= config/config.example.yaml

.PHONY: help install install-hooks lint test test-pg license-check docker-up docker-down deploy terraform-init terraform-plan terraform-apply clean

help: ## print this help
	@awk 'BEGIN {FS = ":.*##"} /^[a-zA-Z0-9_-]+:.*##/ {printf "%-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

install: ## pip install -r requirements.txt -r requirements-dev.txt
	$(PYTHON) -m pip install -r requirements.txt -r requirements-dev.txt

install-hooks: ## pre-commit install
	pre-commit install

lint: ## run flake8 + black --check
	flake8 --max-line-length=120 src/dpe/cli.py scripts/deploy.py
	black --check src/dpe/cli.py scripts/deploy.py

PYTEST_WORKERS ?= auto
PG_CONTAINER ?= dpe-test-pg-$(shell echo $$$$)
test: ## pytest tests/ scripts/ in parallel (pytest-xdist), without PostgreSQL
	PYTHONPATH=src pytest -n $(PYTEST_WORKERS) --dist worksteal -p no:cacheprovider tests/ scripts/
test-pg: ## start a throwaway PostgreSQL 16 container, run the parallel suite against it, remove the container
	@set -e; name=$(PG_CONTAINER); \
	docker run -d --name $$name -e POSTGRES_USER=dpe -e POSTGRES_PASSWORD=dpe-local-only -e POSTGRES_DB=dpe_test \
		-p 127.0.0.1::5432 postgres:16 -c max_connections=400 -c fsync=off -c synchronous_commit=off \
		-c full_page_writes=off >/dev/null; \
	trap 'docker rm -f $$name >/dev/null' EXIT; \
	port=$$(docker port $$name 5432/tcp | head -n1 | sed 's/.*://'); \
	until docker exec $$name pg_isready -U dpe -d dpe_test >/dev/null 2>&1; do sleep 1; done; \
	sleep 2; \
	DPE_REQUIRE_TEST_DATABASE=1 DPE_TEST_DATABASE_URL=postgresql+pg8000://dpe:dpe-local-only@127.0.0.1:$$port/dpe_test \
	PYTHONPATH=src pytest -n $(PYTEST_WORKERS) --dist worksteal -p no:cacheprovider tests/ scripts/

license-check: ## fail on dependency licenses outside the allowlist
	$(PYTHON) scripts/check_licenses.py
docker-up: ## docker compose up -d
	docker compose up -d

docker-down: ## docker compose down
	docker compose down

deploy: ## python3 scripts/deploy.py $(CONFIG)
	$(PYTHON) scripts/deploy.py $(CONFIG)

terraform-init: ## cd terraform/aws && terraform init
	cd terraform/aws && terraform init

terraform-plan: ## cd terraform/aws && terraform plan
	cd terraform/aws && terraform plan

terraform-apply: ## cd terraform/aws && terraform apply
	cd terraform/aws && terraform apply

clean: ## remove __pycache__, .pytest_cache, dist
	find . -type d -name "__pycache__" -prune -exec rm -rf {} +
	find . -type d -name ".pytest_cache" -prune -exec rm -rf {} +
	rm -rf dist
