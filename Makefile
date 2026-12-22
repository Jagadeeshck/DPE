PYTHON ?= python3
CONFIG ?= config/config.example.yaml

.PHONY: help install install-hooks lint test license-check docker-up docker-down deploy terraform-init terraform-plan terraform-apply clean

help: ## print this help
	@awk 'BEGIN {FS = ":.*##"} /^[a-zA-Z0-9_-]+:.*##/ {printf "%-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

install: ## pip install -r requirements.txt -r requirements-dev.txt
	$(PYTHON) -m pip install -r requirements.txt -r requirements-dev.txt

install-hooks: ## pre-commit install
	pre-commit install

lint: ## run flake8 + black --check
	flake8 --max-line-length=120 src/dpe/cli.py scripts/deploy.py
	black --check src/dpe/cli.py scripts/deploy.py

test: ## pytest tests/
	PYTHONPATH=src pytest tests/ scripts/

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
