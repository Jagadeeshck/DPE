"""Test-only backend for the Playwright suite. Production code never imports this module.

It runs the real FastAPI app (``dpe_api.app.create_app``) with the in-memory repository, a fake Terraform runner and
fakes for Snowflake, ServiceNow, Elasticsearch (health gateway), secrets and notifications. The fakes are wired through
``app.dependency_overrides``. A small ``/__e2e`` control router seeds data and drives the worker side (scheduled tick,
clock). Tokens are test-only values of the form ``<tenant>-<role>``.

Run: ``PYTHONPATH=src python tests/e2e/harness/server.py --port 8010``
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
for _path in (ROOT / "src", ROOT / "tests" / "access", ROOT / "tests" / "governance", ROOT / "tests" / "incidents",
              ROOT / "tests" / "auth", ROOT / "tests" / "api"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import uvicorn  # noqa: E402
from fastapi import APIRouter, FastAPI  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from access_fakes import (  # noqa: E402
    BACKEND,
    FakeSender,
    PermissionTrackingClient,
    SecretBackendFake,
    WritePolicy,
    integration_config,
    make_provider,
)
from gov_fakes import FakeServiceNow  # noqa: E402
from gov_helpers import plan_env, setup_project  # noqa: E402
from incident_helpers import FakeGateway, hook, open_incident, register, setup_env  # noqa: E402

import pyotp  # noqa: E402
from auth_world import DictBackend, generated_pem  # noqa: E402

from dpe.secrets import Redactor, SecretResolver  # noqa: E402
from dpe_api.auth_realms import passwords  # noqa: E402
from dpe_api.auth_realms.realms import RealmChainAuthenticator, ensure_tenant_realms, local_realm, system_ctx  # noqa
from dpe_api.auth_realms.role_mapping import local_user_rules  # noqa: E402
from dpe_api.auth_realms.secret_store import SecretStore  # noqa: E402
from dpe_api.auth_realms.services import RateLimiter, RealmServices  # noqa: E402
from dpe_api.auth_realms.tokens import SigningKeyManager  # noqa: E402
from dpe_store.models import SecretRef  # noqa: E402
from dpe.tenancy import DEFAULT_TENANT_ID, Role  # noqa: E402
from dpe_api.access.dependencies import (  # noqa: E402
    get_connector_provider,
    get_external_write_policy,
    get_plugin_trusted_keys,
)
from dpe_api.access.service import AccessService  # noqa: E402
from dpe_api.app import create_app  # noqa: E402
from dpe_api.authn import ChainAuthenticator, TokenAuthenticator, hash_token  # noqa: E402
from dpe_api.dependencies import (  # noqa: E402
    get_authenticator,
    get_realm_services,
    get_repository,
    get_runner,
    get_secret_resolver,
)
from dpe_api.governance.deps import GovernanceServices, get_governance_services  # noqa: E402
from dpe_api.incidents.dependencies import get_clock, get_gateway  # noqa: E402
from dpe_api.obs_dependencies import get_clock as get_obs_clock  # noqa: E402
from dpe_api.obs_dependencies import get_delivery_indexer, get_obs_gateway  # noqa: E402
from dpe_api.routes_observability import get_license_status, get_version_status  # noqa: E402
from dpe_api.sre_dependencies import get_sre_config, get_sre_repository  # noqa: E402
from dpe_obs.delivery.models import DeliveryEvent, SecurityFinding  # noqa: E402
from dpe_obs.license import LicenseStatus  # noqa: E402
from dpe_obs.models import (  # noqa: E402
    Evidence,
    GatewayResult,
    HealthStatus,
    LogPage,
    MetricSeries,
    StreamReport,
    TracePage,
)
from dpe_obs.sre.handover import build_handover  # noqa: E402
from dpe_obs.sre.memory import InMemorySreRepository  # noqa: E402
from dpe_obs.sre.models import TriageRecord  # noqa: E402
from dpe_obs.version import VersionStatus  # noqa: E402
from dpe_api.sre_dependencies import SreConfigStore  # noqa: E402
from dpe_api.incidents.notify import NotificationService, get_notification_sender  # noqa: E402
from dpe_store import InMemoryRepository  # noqa: E402
from dpe_store.models import EnvironmentType  # noqa: E402
from dpe_worker.scheduled import ScheduledTasks  # noqa: E402

TENANTS = ("a", "b")
PORT = [8010]  # set from --port before the world is built
SLUGS = {"a": "acme-e2e", "b": "globex-e2e"}
ISSUER = "https://dpe-e2e.test.invalid"
EXTRA_USERS = {"approver2": Role.approver}


class Clock:
    """Shared by the API, governance and the worker so a test can move time forward."""

    def __init__(self) -> None:
        self.offset = timedelta(0)

    def __call__(self) -> datetime:
        return datetime.now(timezone.utc) + self.offset

    def advance(self, **kwargs: int) -> None:
        self.offset += timedelta(**kwargs)


class FakeRunner:
    """Fake Terraform runner. ``delay`` keeps a run in ``running`` long enough for the console to see it."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.delay = 0.0

    def __call__(self, config_path: str, working_dir: str, plan_only: bool = False) -> dict:
        self.calls.append({"plan_only": plan_only})
        if self.delay and not plan_only:
            time.sleep(self.delay)
        return {"outputs": {"endpoint": "broker.internal", "plan_summary": {"add": 3, "change": 0, "destroy": 0}}}


class FakeObsGateway:
    """Elasticsearch gateway fake for the Monitor, Delivery and SRE reads. Data is per tenant and comes from
    ``/__e2e/seed/observability``. It returns ``ok`` with what was seeded, and empty results for everything else."""

    def __init__(self) -> None:
        self.data: dict[str, dict[str, Any]] = {}

    def _t(self, ctx: Any) -> dict[str, Any]:
        return self.data.setdefault(ctx.tenant_id, {})

    def health(self, ctx: Any, resource_ids: list[str], range: Any) -> GatewayResult:
        states = self._t(ctx).get("health", {})
        return GatewayResult(data=[states[r] for r in resource_ids if r in states], observability_status="ok")

    def metrics(self, ctx: Any, query: Any) -> GatewayResult:
        return GatewayResult(data=MetricSeries(points=self._t(ctx).get("metrics", [])), observability_status="ok")

    def logs(self, ctx: Any, query: Any) -> GatewayResult:
        return GatewayResult(data=LogPage(items=self._t(ctx).get("logs", [])), observability_status="ok")

    def traces(self, ctx: Any, query: Any) -> GatewayResult:
        return GatewayResult(data=TracePage(items=self._t(ctx).get("traces", [])), observability_status="ok")

    def streams(self, ctx: Any, query: Any) -> GatewayResult:
        return GatewayResult(data=StreamReport(streams=[]), observability_status="ok")

    def delivery_events(self, ctx: Any, query: Any) -> GatewayResult:
        return GatewayResult(data=self._t(ctx).get("delivery", []), observability_status="ok")

    def security_findings(self, ctx: Any, query: Any) -> GatewayResult:
        return GatewayResult(data=self._t(ctx).get("findings", []), observability_status="ok")

    def slo_counts(self, ctx: Any, slo_id: str, range: Any) -> GatewayResult:
        return GatewayResult(data=None, observability_status="ok")

    def incidents(self, ctx: Any, query: Any) -> GatewayResult:
        return GatewayResult(data=[], observability_status="ok")


class FakeIndexer:
    """Delivery document sink that keeps nothing: the e2e flows do not post delivery webhooks."""

    def index(self, index: str, document: dict[str, Any], doc_id: str) -> None:
        return None


class World:
    """One in-memory platform: three tenants (default, a, b), a token per role, and every fake."""

    def __init__(self) -> None:
        self.repo = InMemoryRepository()
        self.repo.platform.tenants.create("default", tenant_id=DEFAULT_TENANT_ID)
        self.tokens = TokenAuthenticator(self.repo)
        self.tenant_ids: dict[str, str] = {"default": DEFAULT_TENANT_ID}
        for name in TENANTS:
            # Tenant b has a sign-in provider, so the console lists it as selectable in the tenant switcher.
            settings: dict[str, Any] = {"slug": SLUGS[name], "email_domains": [f"{SLUGS[name]}.test.invalid"]}
            if name == "b":
                settings.update({"oidc_issuer": f"http://127.0.0.1:{PORT[0]}/__oidc", "oidc_client_id": "e2e-b"})
            self.tenant_ids[name] = self.repo.platform.tenants.create(name, settings).id
        for name, tenant_id in self.tenant_ids.items():
            for role in Role:
                user = f"{name}-{role.value}"
                self.tokens.add_hashed_token(hash_token(user), tenant_id, user, role)
            for extra, role in EXTRA_USERS.items():
                user = f"{name}-{extra}"
                self.tokens.add_hashed_token(hash_token(user), tenant_id, user, role)
        # One person who belongs to tenants a (admin) and b (viewer). Token "multi" signs in to tenant a.
        person = self.repo.platform.users.create("multi@example.test", idp_subject="multi-user")
        self.repo.platform.users.add_membership(self.tenant_ids["a"], person.id, Role.admin)
        self.repo.platform.users.add_membership(self.tenant_ids["b"], person.id, Role.viewer)
        self.tokens.add_hashed_token(hash_token("multi"), self.tenant_ids["a"], "multi-user", Role.admin)
        # Native sign-in: a generated signing key in a dict backend, and a generous rate limit for the test run.
        self.auth_backend = DictBackend()
        signing_ref = SecretRef(backend="env", name="DPE_E2E_SIGNING_KEY", scope="platform")
        self.auth_backend.values[signing_ref.name] = generated_pem()
        auth_resolver = SecretResolver({"env": self.auth_backend}, dev_mode=True)
        store = SecretStore(auth_resolver, {"env": self.auth_backend}, "env")
        signer = SigningKeyManager(self.repo.platform.signing_keys, store, lambda: datetime.now(timezone.utc),
                                   signing_ref, dev_mode=True)
        self.realm_services = RealmServices(repo=self.repo, signer=signer, secrets=store, fetcher=None,
                                            limiter=RateLimiter(limit=1000), issuer=ISSUER)
        for name in TENANTS:
            ensure_tenant_realms(self.realm_services, self.repo.platform.tenants.get(self.tenant_ids[name]))
        self.auth = ChainAuthenticator([self.tokens, RealmChainAuthenticator(self.repo, self.realm_services)])
        self.clock = Clock()
        self.runner = FakeRunner()
        self.gateway = FakeGateway()
        self.obs = FakeObsGateway()
        self.indexer = FakeIndexer()
        self.sre = InMemorySreRepository()
        self.sre_config = SreConfigStore()
        self.snowflake = PermissionTrackingClient()
        self.provider, _ = make_provider(self.snowflake)
        self.secrets = SecretBackendFake()
        self.sender = FakeSender()
        self.write_policy = WritePolicy()
        self.servicenow = FakeServiceNow()
        self.governance = GovernanceServices(clock=self.clock, ticket_cache_seconds=0.0)
        self.governance.ticket_client_factory = self.servicenow.factory()

    def resolver(self) -> SecretResolver:
        return SecretResolver({BACKEND: self.secrets})

    def worker_tasks(self) -> ScheduledTasks:
        resolver = self.resolver()
        service = AccessService(self.repo, self.provider, resolver, Redactor(), self.write_policy,
                                NotificationService(self.repo, resolver, Redactor(), self.sender), self.clock)
        return ScheduledTasks(self.repo, service, clock=self.clock)


STATE: dict[str, Any] = {}
_LOCK = threading.Lock()


def world() -> World:
    return STATE["world"]


class _Helper:
    """The slice of a test ``World`` that the shared test helpers use, backed by the live harness world."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    @property
    def repo(self) -> InMemoryRepository:
        return world().repo

    @property
    def tenant_ids(self) -> dict[str, str]:
        return world().tenant_ids

    @property
    def services(self) -> GovernanceServices:
        return world().governance

    def headers(self, tenant: str, role: str = "admin") -> dict[str, str]:
        return {"Authorization": f"Bearer {tenant}-{role}"}


control = APIRouter(prefix="/__e2e")


def _reset() -> None:
    STATE["world"] = World()


@control.post("/reset")
def reset() -> dict[str, Any]:
    with _LOCK:
        _reset()
    return {"tenants": world().tenant_ids}


@control.get("/tenants")
def tenants() -> dict[str, str]:
    return world().tenant_ids


@control.post("/runner")
def runner_settings(body: dict[str, Any]) -> dict[str, Any]:
    world().runner.delay = float(body.get("delay", 0))
    return {"delay": world().runner.delay, "calls": world().runner.calls}


@control.post("/seed/project")
def seed_project(body: dict[str, Any]) -> dict[str, Any]:
    """Project with an active account and a development and a production environment."""
    tenant = body.get("tenant", "a")
    ids = setup_project(_Helper(STATE["client"]), tenant,
                        envs=(("dev", EnvironmentType.development), ("prod", EnvironmentType.production)))
    return {"project": ids["project"], "dev": ids["envs"]["dev"], "prod": ids["envs"]["prod"]}


@control.post("/seed/plan")
def seed_plan(body: dict[str, Any]) -> dict[str, Any]:
    helper = _Helper(STATE["client"])
    blueprint, run = plan_env(helper, body["project"], body["environment"], body.get("tenant", "a"))
    return {"blueprint": blueprint, "run": run}


@control.post("/seed/incident")
def seed_incident(body: dict[str, Any]) -> dict[str, Any]:
    """Environment with blueprint v1, a DataObs registration and an open incident whose resource is unhealthy."""
    helper = _Helper(STATE["client"])
    tenant = body.get("tenant", "a")
    ids = setup_env(helper, tenant)
    registration, key = register(helper, world().secrets, tenant)
    incident = open_incident(helper, registration, key, ref=body.get("ref", "inc-1"), environment_id=ids["env"],
                             title=body.get("title", "Broker saturated"))
    world().gateway.set_health("res-1", "unhealthy")
    return {**ids, "incident": incident["id"], "registration": registration, "key": key}


@control.post("/seed/observability")
def seed_observability(body: dict[str, Any]) -> dict[str, Any]:
    """Monitor data for one tenant: an active compute resource with health, metrics, logs and traces, one pipeline
    run and one security finding. The documents have the shape of the Elasticsearch ones."""
    tenant = body.get("tenant", "a")
    tenant_id = world().tenant_ids[tenant]
    ctx = system_ctx(world().repo.platform.tenants.get(tenant_id), "e2e-setup")
    resource = world().repo.for_tenant(ctx).platform_resources.register(
        "compute", "aws", body.get("external_id", "i-e2e0001"), body.get("name", "web-1"), body.get("environment_id"))
    now = world().clock()
    stamp = now.isoformat()
    store = world().obs.data.setdefault(tenant_id, {})
    store["health"] = {resource.id: HealthStatus(
        state="healthy", resource_id=resource.id,
        evidence=[Evidence(source="web-1", observed_at=now, metric="cpu_utilization", value=12)])}
    store["metrics"] = [{"@timestamp": (now - timedelta(minutes=m)).isoformat(), "metric": "cpu_utilization",
                         "value": 10 + m, "dpe.component": "web-1"} for m in (3, 2, 1)]
    store["logs"] = [{"@timestamp": stamp, "log": {"level": "error"}, "message": "e2e disk almost full"}]
    store["traces"] = [{"@timestamp": stamp, "trace": {"id": "trace-e2e-1"}, "span": {"name": "GET /orders"},
                        "duration_ms": 42, "event": {"outcome": "success"}}]
    store["delivery"] = [DeliveryEvent(source="github", run_id="run-e2e-1", project_id="p1", status="succeeded",
                                       pipeline="build-e2e", started_at=now, finished_at=now)]
    store["findings"] = [SecurityFinding(tool="trivy", kind="dependency", rule_id="CVE-E2E-1", severity="high",
                                         title="e2e finding", location="app/lib", project_id="p1", observed_at=now)]
    return {"resource": resource.id, "name": resource.name}


@control.post("/seed/handover")
def seed_handover(body: dict[str, Any]) -> dict[str, Any]:
    """A Night_Shift handover report for a tenant, built from one triage record (as the worker does)."""
    tenant_id = world().tenant_ids[body.get("tenant", "a")]
    ctx = system_ctx(world().repo.platform.tenants.get(tenant_id), "e2e-setup")
    now = world().clock()
    view = world().sre.for_tenant(ctx)
    view.triage.create(TriageRecord(id="inc-night-1", triaged_at=now - timedelta(hours=1),
                                    actions=[body.get("action", "restarted consumer")], pending_decisions=[]))
    report = build_handover(now - timedelta(hours=8), now, view.triage.list(), [])
    view.handover_reports.create(report)
    return {"periods": 1}


@control.post("/health")
def set_health(body: dict[str, Any]) -> dict[str, str]:
    world().gateway.set_health(body.get("resource_id", "res-1"), body["state"])
    return {"state": body["state"]}


@control.post("/incident-event")
def incident_event(body: dict[str, Any]) -> dict[str, Any]:
    """A signed DataObs webhook, for example a ``cleared`` update."""
    resp = hook(_Helper(STATE["client"]), body["registration"], body["key"], body["payload"])
    return {"status": resp.status_code}


@control.post("/secret")
def add_secret(body: dict[str, Any]) -> dict[str, str]:
    world().secrets.add(body["name"])
    return {"name": body["name"]}


@control.post("/snowflake/state")
def snowflake_state(body: dict[str, Any] | None = None) -> dict[str, Any]:
    client = world().snowflake
    return {
        "roles": sorted(client.roles),
        "privileges": sorted([list(p) for p in client.privileges]),
        "members": sorted([list(m) for m in client.members]),
        "executed": len(client.executed),
    }


@control.post("/snowflake/integration")
def snowflake_integration(body: dict[str, Any]) -> dict[str, Any]:
    """Save the connector integration for a tenant through the public API. Returns the response status."""
    tenant = body.get("tenant", "a")
    name = f"dpe/tenants/{world().tenant_ids[tenant]}/snowflake-admin"
    world().secrets.add(name)
    ref = {"backend": BACKEND, "name": name, "scope": world().tenant_ids[tenant]}
    headers = _Helper(STATE["client"]).headers(tenant)
    resp = STATE["client"].put("/v1/integrations/connectors/snowflake", headers=headers,
                               json={"admin_ref": ref, "config": integration_config(False, body.get("data_owner"))})
    return {"status": resp.status_code}


@control.post("/servicenow/integration")
def servicenow_integration(body: dict[str, Any]) -> dict[str, Any]:
    tenant = body.get("tenant", "a")
    name = f"dpe/tenants/{world().tenant_ids[tenant]}/servicenow"
    world().secrets.add(name)
    ref = {"backend": BACKEND, "name": name, "scope": world().tenant_ids[tenant]}
    resp = STATE["client"].put("/v1/integrations/servicenow", headers=_Helper(STATE["client"]).headers(tenant),
                               json={"instance_url": "https://acme.service-now.com", "client_ref": ref})
    return {"status": resp.status_code}


@control.post("/servicenow/ticket")
def servicenow_ticket(body: dict[str, Any]) -> dict[str, Any]:
    now = world().clock()
    world().servicenow.set_ticket(
        body["number"], body.get("state", "approved"), now + timedelta(hours=body.get("start_hours", -1)),
        now + timedelta(hours=body.get("end_hours", 1)), body["change_request_id"])
    return {"number": body["number"]}


@control.post("/seed/user")
def seed_user(body: dict[str, Any]) -> dict[str, Any]:
    """A native user of a tenant. The test generates the password at run time and sends it here; it is never logged
    or returned."""
    tenant = body.get("tenant", "a")
    record = world().repo.platform.tenants.get(world().tenant_ids[tenant])
    repo = world().repo.for_tenant(system_ctx(record, "e2e-setup"))
    username = body["username"]
    user = repo.local_users.create(username, f"{username}@{SLUGS[tenant]}.test.invalid",
                                   passwords.hash_password(body["password"]), bool(body.get("must_change", False)))
    repo.role_mappings.create(f"local:{username}", [body.get("role", "viewer")],
                              local_user_rules(local_realm(repo).id, user.id))
    return {"username": username, "email": user.email, "slug": SLUGS[tenant]}


@control.post("/totp")
def totp(body: dict[str, Any]) -> dict[str, str]:
    """The current code for a setup key the console showed. Stands in for the user's authenticator app."""
    return {"code": pyotp.TOTP(body["secret"]).now()}


@control.post("/tick")
def tick() -> dict[str, Any]:
    """Run the scheduled worker once, like the worker process would."""
    outcome = world().worker_tasks().tick()
    return {"ok": True, "failed": getattr(outcome, "failed", None) or []}


@control.post("/clock/advance")
def advance(body: dict[str, Any]) -> dict[str, Any]:
    world().clock.advance(**{k: int(v) for k, v in body.items()})
    return {"now": world().clock().isoformat()}


def build_app() -> FastAPI:
    _reset()
    app = create_app()
    # The console runs on another origin in the test run.
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
    app.include_router(control)
    app.dependency_overrides[get_repository] = lambda: world().repo
    app.dependency_overrides[get_authenticator] = lambda: world().auth
    app.dependency_overrides[get_realm_services] = lambda: world().realm_services
    app.dependency_overrides[get_runner] = lambda: world().runner
    app.dependency_overrides[get_gateway] = lambda: world().gateway
    app.dependency_overrides[get_clock] = lambda: world().clock
    app.dependency_overrides[get_obs_clock] = lambda: world().clock
    app.dependency_overrides[get_obs_gateway] = lambda: world().obs
    app.dependency_overrides[get_delivery_indexer] = lambda: world().indexer
    app.dependency_overrides[get_sre_repository] = lambda: world().sre
    app.dependency_overrides[get_sre_config] = lambda: world().sre_config
    app.dependency_overrides[get_version_status] = lambda: VersionStatus(
        status="ok", elasticsearch_version="9.6.0", kibana_version="9.6.0")
    app.dependency_overrides[get_license_status] = lambda: LicenseStatus(type="trial", status="active")
    app.dependency_overrides[get_notification_sender] = lambda: world().sender
    app.dependency_overrides[get_secret_resolver] = lambda: world().resolver()
    app.dependency_overrides[get_connector_provider] = lambda: world().provider
    app.dependency_overrides[get_external_write_policy] = lambda: world().write_policy
    app.dependency_overrides[get_plugin_trusted_keys] = lambda: {}
    app.dependency_overrides[get_governance_services] = lambda: world().governance
    STATE["client"] = TestClient(app)
    return app


def _exit_with_parent() -> None:
    """Stop when the process that started the harness is gone, so a killed test run leaves no server behind."""
    import os
    parent = os.getppid()

    def watch() -> None:
        while True:
            time.sleep(2)
            if os.getppid() != parent:
                os._exit(0)

    threading.Thread(target=watch, daemon=True).start()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8010)
    args = parser.parse_args()
    PORT[0] = args.port
    _exit_with_parent()
    import os
    import tempfile

    os.environ.setdefault("DPE_WORK_ROOT", os.path.join(tempfile.gettempdir(), "dpe-e2e-work"))
    os.environ.pop("DPE_API_TOKEN", None)
    os.environ.pop("DPE_API_USERS", None)
    uvicorn.run(build_app(), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
