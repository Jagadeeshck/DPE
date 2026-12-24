"""Set up one tenant on the Elasticsearch-direct backend: ``python -m dpe_obs.setup_cli --tenant-id <id>``.

Creates or updates the tenant's templates, data streams, Kibana space, roles and role mapping, and records the
Platform_Resources. Safe to run again. Needs ``DPE_DATABASE_URL``, ``DPE_ELASTICSEARCH_URL`` and ``DPE_KIBANA_URL``
(https) and the API key named by ``DPE_ELASTICSEARCH_API_KEY_ENV``. Alert rules are created through
``ElasticsearchBackend.ensure_incident_rule``.
"""
from __future__ import annotations
import argparse
import sys
from dpe.db_settings import DatabaseSettingsError, resolve_database_url
from dpe_obs.backend import build_backend, observability_backend
from dpe_obs.es_backend import ElasticsearchBackend
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dpe_obs.setup_cli")
    parser.add_argument("--tenant-id", required=True)
    args = parser.parse_args(argv)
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
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
