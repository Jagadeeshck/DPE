"""Render the OTel collector config with tenant attribution from ``ansible/roles/otel/templates/otel-config.yml.j2``."""
from __future__ import annotations

import re
from pathlib import Path

import yaml
from jinja2 import Environment, StrictUndefined

from dpe.tenancy import TenantContext
from dpe_store.models import SecretRef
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
                                          api_key_env: str = "DPE_ES_API_KEY") -> str:
    """Collector YAML that exports straight to the tenant's Elasticsearch 9.6 data streams.
    The tenant comes from ``ctx``. Auth is an API key held behind ``api_key_ref`` (scope must be the tenant); the
    runtime exports the resolved value into the environment variable ``api_key_env``. Only that name is rendered.
    """
    tenant = safe_tenant_id(ctx.tenant_id)
    if api_key_ref.scope != tenant:
        raise ValueError("api key reference is scoped to another tenant")
    _check(project, environment, component, api_key_env)
    if not re.match(r"^https?://[^\s\"']+\Z", elasticsearch_endpoint):
        raise ValueError("invalid Elasticsearch endpoint")
    return _render(observability_backend="elasticsearch", dataobs_tenant=tenant, dataobs_project=project,
                   dataobs_environment=environment, dataobs_component=component,
                   elasticsearch_endpoint=elasticsearch_endpoint, elasticsearch_api_key_env=api_key_env)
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
