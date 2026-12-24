"""The Kibana signal token: a per-tenant secret, separate from the DataObs HMAC registration secret.

The Kibana webhook connector sends it in ``X-DPE-Token`` and ``POST /v1/hooks/kibana/alerts`` compares it in constant
time. Only the reference is derived here, from settings; the value is resolved inside the job or request that needs
it. ``DPE_KIBANA_SIGNAL_SECRET_BACKEND`` defaults to ``platform-file`` when ``DPE_ELASTICSEARCH_MODE=bundled`` (a
file under ``DPE_PLATFORM_SECRETS_DIR``, created with ``python -m dpe_obs.signal_token_cli create``) and to
``aws-secretsmanager`` otherwise. It may be ``env`` only with ``DPE_DEV_MODE=true``. ``platform-file`` is not a
``dpe_store.SecretRef`` backend, so a tenant cannot point a stored reference at it; the reference here is a
``PlatformSecretRef`` with the same ``backend``, ``name`` and ``scope`` fields.
``DPE_KIBANA_SIGNAL_SECRET_TEMPLATE`` defaults to
``dpe/tenants/{tenant_id}/kibana-signal-token``.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

from dpe.secrets import PLATFORM_FILE_BACKEND, parse_dev_mode
from dpe_obs.backend import elasticsearch_mode
from dpe_obs.es_backend import check_secret_ref_scope
from dpe_obs.query import safe_tenant_id
from dpe_store.models import SecretRef

BACKEND_ENV = "DPE_KIBANA_SIGNAL_SECRET_BACKEND"
TEMPLATE_ENV = "DPE_KIBANA_SIGNAL_SECRET_TEMPLATE"
DEFAULT_BACKEND = "aws-secretsmanager"
DEFAULT_TEMPLATE = "dpe/tenants/{tenant_id}/kibana-signal-token"
_BACKENDS = ("aws-secretsmanager", "gcp-secretmanager", "azure-keyvault", "env", PLATFORM_FILE_BACKEND)
@dataclass(frozen=True)
class PlatformSecretRef:
    """A reference to a platform-provisioned file secret. Same shape as ``SecretRef``; holds no value."""
    backend: str
    name: str
    scope: str


def signal_token_ref(tenant_id: str, environ: Mapping[str, str] | None = None) -> SecretRef | PlatformSecretRef:
    """The SecretRef of the tenant's Kibana signal token. Raises ``ValueError`` (naming the setting only) for an
    unknown backend, ``env`` outside dev mode, a template without ``{tenant_id}``, or a name outside the tenant."""
    env = environ if environ is not None else os.environ
    default = PLATFORM_FILE_BACKEND if elasticsearch_mode(env) == "bundled" else DEFAULT_BACKEND
    backend = env.get(BACKEND_ENV, "").strip() or default
    if backend not in _BACKENDS:
        raise ValueError(f"{BACKEND_ENV} is not a supported secret backend")
    if backend == "env" and not parse_dev_mode(env):
        raise ValueError(f"{BACKEND_ENV}=env is allowed only with DPE_DEV_MODE=true")
    template = env.get(TEMPLATE_ENV, "").strip() or DEFAULT_TEMPLATE
    if "{tenant_id}" not in template:
        raise ValueError(f"{TEMPLATE_ENV} must contain {{tenant_id}}")
    tenant = safe_tenant_id(tenant_id)
    name = template.replace("{tenant_id}", tenant)
    if backend == PLATFORM_FILE_BACKEND:
        ref: SecretRef | PlatformSecretRef = PlatformSecretRef(backend=backend, name=name, scope=tenant_id)
    else:
        ref = SecretRef(backend=backend, name=name, scope=tenant_id)  # type: ignore[arg-type]
    check_secret_ref_scope(ref, tenant_id)
    return ref
