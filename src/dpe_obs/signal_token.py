"""The Kibana signal token: a per-tenant secret, separate from the DataObs HMAC registration secret.

The Kibana webhook connector sends it in ``X-DPE-Token`` and ``POST /v1/hooks/kibana/alerts`` compares it in constant
time. Only the reference is derived here, from settings; the value is resolved inside the job or request that needs
it. ``DPE_KIBANA_SIGNAL_SECRET_BACKEND`` defaults to ``aws-secretsmanager`` and may be ``env`` only with
``DPE_DEV_MODE=true``. ``DPE_KIBANA_SIGNAL_SECRET_TEMPLATE`` defaults to
``dpe/tenants/{tenant_id}/kibana-signal-token``.
"""
from __future__ import annotations

import os
from typing import Mapping

from dpe.secrets import parse_dev_mode
from dpe_obs.es_backend import check_secret_ref_scope
from dpe_obs.query import safe_tenant_id
from dpe_store.models import SecretRef

BACKEND_ENV = "DPE_KIBANA_SIGNAL_SECRET_BACKEND"
TEMPLATE_ENV = "DPE_KIBANA_SIGNAL_SECRET_TEMPLATE"
DEFAULT_BACKEND = "aws-secretsmanager"
DEFAULT_TEMPLATE = "dpe/tenants/{tenant_id}/kibana-signal-token"
_BACKENDS = ("aws-secretsmanager", "gcp-secretmanager", "azure-keyvault", "env")


def signal_token_ref(tenant_id: str, environ: Mapping[str, str] | None = None) -> SecretRef:
    """The SecretRef of the tenant's Kibana signal token. Raises ``ValueError`` (naming the setting only) for an
    unknown backend, ``env`` outside dev mode, a template without ``{tenant_id}``, or a name outside the tenant."""
    env = environ if environ is not None else os.environ
    backend = env.get(BACKEND_ENV, "").strip() or DEFAULT_BACKEND
    if backend not in _BACKENDS:
        raise ValueError(f"{BACKEND_ENV} is not a supported secret backend")
    if backend == "env" and not parse_dev_mode(env):
        raise ValueError(f"{BACKEND_ENV}=env is allowed only with DPE_DEV_MODE=true")
    template = env.get(TEMPLATE_ENV, "").strip() or DEFAULT_TEMPLATE
    if "{tenant_id}" not in template:
        raise ValueError(f"{TEMPLATE_ENV} must contain {{tenant_id}}")
    tenant = safe_tenant_id(tenant_id)
    ref = SecretRef(backend=backend, name=template.replace("{tenant_id}", tenant), scope=tenant_id)
    check_secret_ref_scope(ref, tenant_id)
    return ref
