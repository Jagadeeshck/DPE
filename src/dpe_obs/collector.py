"""Render the OTel collector config with tenant attribution from ``ansible/roles/otel/templates/otel-config.yml.j2``."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Mapping

import yaml
from jinja2 import Environment, StrictUndefined

from dpe.tenancy import TenantContext
from dpe_store.models import SecretRef
from dpe_obs.es_http import _dev_mode
from dpe_obs.query import safe_tenant_id

TEMPLATE_PATH = Path(__file__).resolve().parents[2] / "ansible" / "roles" / "otel" / "templates" / "otel-config.yml.j2"
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}\Z")


def render_collector_config(ctx: TenantContext, project: str, environment: str, component: str,
                            otlp_endpoint: str, token_env: str = "DATAOBS_INGEST_TOKEN") -> str:
    """Return collector YAML. The tenant comes from ``ctx`` only. The token is an env-var name, never a value."""
    _check(project, environment, component, token_env)
    if not re.match(r"^https?://[^\s\"']+\Z", otlp_endpoint):
        raise ValueError("invalid OTLP endpoint")
    return _render(observability_backend="dataobs", dataobs_tenant=safe_tenant_id(ctx.tenant_id),
                   dataobs_project=project, dataobs_environment=environment, dataobs_component=component,
                   dataobs_otlp_endpoint=otlp_endpoint, dataobs_token_env=token_env)
def render_elasticsearch_collector_config(ctx: TenantContext, project: str, environment: str, component: str,
                                          elasticsearch_endpoint: str, api_key_ref: SecretRef,
                                          api_key_env: str = "DPE_ES_API_KEY", ca_file: str | None = None,
                                          environ: Mapping[str, str] | None = None) -> str:
    """Collector YAML that exports straight to the tenant's Elasticsearch 9.6 data streams.
    The tenant comes from ``ctx``. Auth is an API key held behind ``api_key_ref`` (scope must be the tenant); the
    runtime exports the resolved value into the environment variable ``api_key_env``. Only that name is rendered.
    The endpoint must be https so the key is never sent in clear text; plain http is accepted only when
    ``DPE_DEV_MODE=true``. ``ca_file`` (an absolute path) is rendered into the exporter's ``tls.ca_file``.
    """
    tenant = safe_tenant_id(ctx.tenant_id)
    from dpe_obs.es_backend import check_secret_ref_scope
    check_secret_ref_scope(api_key_ref, tenant)
    _check(project, environment, component, api_key_env)
    env = environ if environ is not None else os.environ
    scheme = r"https?" if _dev_mode(env) else "https"
    if not re.match(rf"^{scheme}://[^\s\"']+\Z", elasticsearch_endpoint):
        raise ValueError("the Elasticsearch endpoint must be a valid https URL (http only with DPE_DEV_MODE=true)")
    if ca_file is not None and not re.match(r"^/[A-Za-z0-9._/-]{1,255}\Z", ca_file):
        raise ValueError("ca_file must be an absolute path")
    variables = {"elasticsearch_ca_file": ca_file} if ca_file else {}
    return _render(observability_backend="elasticsearch", dataobs_tenant=tenant, dataobs_project=project,
                   dataobs_environment=environment, dataobs_component=component,
                   elasticsearch_endpoint=elasticsearch_endpoint, elasticsearch_api_key_env=api_key_env,
                   **variables)
def _check(project: str, environment: str, component: str, env_name: str) -> None:
    for label, value in (("project", project), ("environment", environment), ("component", component)):
        if not _ID_RE.match(value or ""):
            raise ValueError(f"invalid {label}")
    if not _ENV_RE.match(env_name):
        raise ValueError("token_env must be an environment variable name")
def _render(**variables: str) -> str:
    env = Environment(undefined=StrictUndefined, keep_trailing_newline=True, autoescape=False)
    rendered = env.from_string(TEMPLATE_PATH.read_text(encoding="utf-8")).render(**variables)
    yaml.safe_load(rendered)  # fail early on malformed output
    return rendered
