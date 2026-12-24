"""Set up one tenant on the Elasticsearch-direct backend: ``python -m dpe_obs.setup_cli --tenant-id <id>``.

Creates or updates the tenant's templates, data streams, Kibana space, roles and role mapping, and records the
Platform_Resources. Safe to run again. Needs ``DPE_DATABASE_URL``, ``DPE_ELASTICSEARCH_URL`` and ``DPE_KIBANA_URL``
(https) and the API key named by ``DPE_ELASTICSEARCH_API_KEY_ENV`` (or the file in
``DPE_ELASTICSEARCH_API_KEY_FILE``). With ``--rules`` it also (re)creates the default alert rules for every
environment of the tenant through ``ObservabilityProvisioner`` (needs ``DPE_PUBLIC_URL``).

Rotating the Kibana signal token: write the new value to the secret named by ``dpe_obs.signal_token.signal_token_ref``
(``DPE_KIBANA_SIGNAL_SECRET_TEMPLATE``), then run this command with ``--rules``. Re-creating a rule rewrites its
webhook connector with the new value; until then Kibana keeps sending the old token and DPE answers 401.
"""
from __future__ import annotations
import argparse
import os
import sys
from typing import Any
from dpe.db_settings import DatabaseSettingsError, resolve_database_url
from dpe_obs.backend import build_backend, observability_backend, validate_observability_settings
from dpe_obs.es_backend import ElasticsearchBackend
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dpe_obs.setup_cli")
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--rules", action="store_true",
                        help="also (re)create the default alert rules for every environment of the tenant")
    args = parser.parse_args(argv)
    try:
        validate_observability_settings()
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if observability_backend() != "elasticsearch":
        print("DPE_OBSERVABILITY_BACKEND is not elasticsearch; nothing to set up", file=sys.stderr)
        return 2
    try:
        url = resolve_database_url()
    except DatabaseSettingsError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not url:
        print("DPE_DATABASE_URL is required", file=sys.stderr)
        return 2
    from dpe_api.access.service import WORKER_USER, system_ctx
    from dpe_store.postgres import PostgresRepository
    repository = PostgresRepository(url)
    tenant = repository.platform.tenants.get(args.tenant_id)
    if tenant is None:
        print("unknown tenant", file=sys.stderr)
        return 1
    backend = build_backend(resources_for=lambda c: repository.for_tenant(c).platform_resources)
    if not isinstance(backend, ElasticsearchBackend):
        print("Elasticsearch and Kibana URLs must be set and use https", file=sys.stderr)
        return 2
    try:
        recorded = backend.setup_tenant(system_ctx(tenant.id, tenant.status, WORKER_USER))
    except Exception as exc:  # noqa: BLE001 - report the type only; messages may carry request detail
        print(f"setup failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"set up {len(recorded)} resources for tenant {tenant.id}")
    if args.rules:
        return _create_rules(repository, backend, tenant, system_ctx(tenant.id, tenant.status, WORKER_USER))
    return 0


def _create_rules(repository: Any, backend: ElasticsearchBackend, tenant: Any, ctx: Any) -> int:
    from dpe_obs.post_apply import ObservabilityProvisioner
    resolver = _secret_resolver()
    provisioner = ObservabilityProvisioner(backend, resolver)
    tenant_repo = repository.for_tenant(ctx)
    created = 0
    try:
        for environment in tenant_repo.environments.list():
            blueprint = tenant_repo.blueprints.latest(environment.id)
            components = blueprint.components if blueprint is not None else []
            if provisioner.provision(ctx, tenant_repo, environment.project_id, environment.id, components):
                created += 1
    except Exception as exc:  # noqa: BLE001 - report the type only; messages may carry request detail
        print(f"rule setup failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"default alert rules created or updated for {created} environments of tenant {tenant.id}")
    return 0 if created else 1


def _secret_resolver() -> Any:
    from dpe.secrets import (
        PLATFORM_FILE_BACKEND, TENANT_NAME_PREFIXES, AwsSecretsManagerBackend, PlatformFileSecretBackend,
        SecretResolver, parse_dev_mode,
    )
    dev_mode = parse_dev_mode()
    aws = AwsSecretsManagerBackend(region=os.environ.get("DPE_AWS_SECRETS_REGION") or os.environ.get("AWS_REGION"),
                                   reader_role_arn=os.environ.get("DPE_AWS_SECRETS_READER_ROLE_ARN") or None,
                                   allow_ambient=dev_mode)
    return SecretResolver({"aws-secretsmanager": aws, PLATFORM_FILE_BACKEND: PlatformFileSecretBackend.from_env()},
                          dev_mode=dev_mode, name_prefixes=TENANT_NAME_PREFIXES)
if __name__ == "__main__":
    raise SystemExit(main())
