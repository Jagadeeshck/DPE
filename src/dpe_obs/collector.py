"""Render the OTel collector config with tenant attribution from ``ansible/roles/otel/templates/otel-config.yml.j2``."""
from __future__ import annotations

import re
from pathlib import Path

import yaml
from jinja2 import Environment, StrictUndefined

from dpe.tenancy import TenantContext
from dpe_obs.query import safe_tenant_id

TEMPLATE_PATH = Path(__file__).resolve().parents[2] / "ansible" / "roles" / "otel" / "templates" / "otel-config.yml.j2"
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}\Z")


def render_collector_config(ctx: TenantContext, project: str, environment: str, component: str,
                            otlp_endpoint: str, token_env: str = "DATAOBS_INGEST_TOKEN") -> str:
    """Return collector YAML. The tenant comes from ``ctx`` only. The token is an env-var name, never a value."""
    for label, value in (("project", project), ("environment", environment), ("component", component)):
        if not _ID_RE.match(value or ""):
            raise ValueError(f"invalid {label}")
    if not _ENV_RE.match(token_env):
        raise ValueError("token_env must be an environment variable name")
    if not re.match(r"^https?://[^\s\"']+\Z", otlp_endpoint):
        raise ValueError("invalid OTLP endpoint")
    env = Environment(undefined=StrictUndefined, keep_trailing_newline=True, autoescape=False)
    template = env.from_string(TEMPLATE_PATH.read_text(encoding="utf-8"))
    rendered = template.render(
        observability_backend="dataobs", dataobs_tenant=safe_tenant_id(ctx.tenant_id), dataobs_project=project,
        dataobs_environment=environment, dataobs_component=component, dataobs_otlp_endpoint=otlp_endpoint,
        dataobs_token_env=token_env,
    )
    yaml.safe_load(rendered)  # fail early on malformed output
    return rendered
