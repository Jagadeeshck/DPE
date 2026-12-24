"""After a successful apply: register the run's resources and create the default Kibana alert rules.

``ObservabilityProvisioner.after_apply`` runs in the worker with the job's ``TenantContext``, only for an apply run
and only on the Elasticsearch backend. It calls ``register_resources`` for the blueprint's components and then
``ensure_incident_rule`` for every default monitor (``monitors/default.yaml``), with the tenant's Kibana signal token
reference (``dpe_obs.signal_token``). Every call is an upsert, so a repeat apply creates no duplicates, and nothing
here ever fails the run: errors are logged by type and redacted text only.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Mapping

from dpe.secrets import SecretResolver
from dpe.tenancy import TenantContext
from dpe_obs.backend import observability_backend
from dpe_obs.es_backend import ElasticsearchBackend
from dpe_obs.monitors import render_default_monitors
from dpe_obs.redact import redact_text
from dpe_obs.registration import ResourceRegistration
from dpe_obs.signal_token import signal_token_ref
from dpe_obs.sre.management import AlertRuleSpec

logger = logging.getLogger(__name__)

PUBLIC_URL_ENV = "DPE_PUBLIC_URL"


def monitor_spec(monitor: dict[str, Any]) -> AlertRuleSpec:
    """Map one rendered catalog monitor to an ``AlertRuleSpec``."""
    condition = monitor["condition"]
    return AlertRuleSpec(id=monitor["id"], name=monitor.get("title") or monitor["id"], metric=condition["metric"],
                         aggregation=condition.get("aggregation", "max"), operator=condition.get("operator", ">"),
                         threshold=condition["threshold"], window=condition.get("window", "5m"),
                         severity=monitor.get("severity", "medium"))


class ObservabilityProvisioner:
    """``backend`` is an ``ElasticsearchBackend``; ``settings`` is the environment (``DPE_PUBLIC_URL``, signal
    token settings)."""

    def __init__(self, backend: ElasticsearchBackend, resolver: SecretResolver,
                 settings: Mapping[str, str] | None = None) -> None:
        self._backend = backend
        self._resolver = resolver
        self._settings = settings if settings is not None else os.environ

    def after_apply(self, ctx: TenantContext, run: Any, tenant_repo: Any) -> bool:
        """Provision after ``run`` (a succeeded apply run). Returns True when the rules were created. Never raises."""
        try:
            if getattr(run.action, "value", run.action) != "apply":
                return False
            if observability_backend(self._settings) != "elasticsearch":
                return False
            blueprint = tenant_repo.blueprints.get_version(run.environment_id, run.blueprint_version)
            components = blueprint.components if blueprint is not None else []
            return self.provision(ctx, tenant_repo, run.project_id, run.environment_id, components)
        except Exception as exc:  # noqa: BLE001 - observability setup must never fail the run
            logger.warning("observability after apply failed (%s): %s", type(exc).__name__,
                           redact_text(str(exc)))
            return False

    def provision(self, ctx: TenantContext, tenant_repo: Any, project_id: str, environment_id: str,
                  components: list[dict[str, Any]]) -> bool:
        """Register the components and (re)create the default rules for one environment. Raises on a backend
        failure; ``after_apply`` catches it."""
        resources = [ResourceRegistration(resource_id=str(c.get("name") or c["type"]),
                                          component=str(c.get("name") or c["type"]), component_type=str(c["type"]))
                     for c in components if isinstance(c, dict) and c.get("type")]
        result = self._backend.register_resources(ctx, project_id, environment_id, resources)
        if result.failed:
            logger.warning("tenant observability setup failed; default alert rules were not created")
            return False
        registration = tenant_repo.dataobs_registrations.get()
        if registration is None:
            logger.warning("no DataObs registration for the tenant; default alert rules were not created")
            return False
        public_url = self._settings.get(PUBLIC_URL_ENV, "").strip()
        if not public_url:
            logger.warning("%s is not set; default alert rules were not created", PUBLIC_URL_ENV)
            return False
        token_ref = signal_token_ref(ctx.tenant_id, self._settings)
        for monitor in render_default_monitors(ctx):
            self._backend.ensure_incident_rule(ctx, monitor_spec(monitor), public_url, registration.id, token_ref,
                                               self._resolver, environment_id)
        return True
