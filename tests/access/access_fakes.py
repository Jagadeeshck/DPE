"""Fakes for the access tests. No real Snowflake is ever called; secret values are generated at run time."""
from __future__ import annotations

import base64
import io
import json
import re
import secrets
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from dpe.secrets import SecretBackendUnavailable
from dpe_api.access.connectors import ConnectorProvider, connector_config
from dpe_connectors.models import AccessMode, GrantPlan, PlannedPrivilege
from dpe_connectors.plugins import MANIFEST_NAME, SIGNATURE_NAME, compute_payload_hash
from dpe_connectors.snowflake import SnowflakeClient, SnowflakeConfig, SnowflakeConnector

BACKEND = "aws-secretsmanager"
ACCOUNT = "acme-xy12345"
_GRANT = re.compile(r'^GRANT (?P<priv>.+?) ON (?P<obj>.+) TO ROLE "(?P<role>.+)"$')
_REVOKE = re.compile(r'^REVOKE (?P<priv>.+?) ON (?P<obj>.+) FROM ROLE "(?P<role>.+)"$')


class PermissionTrackingClient(SnowflakeClient):
    """Fake Snowflake that keeps roles, role privileges and role memberships, so tests can compare snapshots."""

    def __init__(self, fail_on: str | None = None) -> None:
        self.roles: set[str] = set()
        self.privileges: set[tuple[str, str, str]] = set()
        self.members: set[tuple[str, str]] = set()
        self.executed: list[str] = []
        self.fail_on = fail_on
        self.last_secret: str | None = None

    def seed(self, role: str, privilege: str, obj: str) -> None:
        """An unrelated permission that exists before any DPE grant."""
        self.roles.add(role)
        self.privileges.add((role, privilege, obj))

    def snapshot(self) -> frozenset:
        return frozenset({("role", r) for r in self.roles} | {("priv", *p) for p in self.privileges}
                         | {("member", *m) for m in self.members})

    def privileges_of(self, role: str) -> set[tuple[str, str]]:
        return {(p, o) for r, p, o in self.privileges if r == role}

    def execute(self, sql: str) -> list[dict[str, Any]]:
        self.executed.append(sql)
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("platform refused the statement")
        if sql.startswith("CREATE ROLE IF NOT EXISTS"):
            self.roles.add(sql.split('"')[1])
        elif sql.startswith("GRANT ROLE"):
            match = re.match(r'^GRANT ROLE "(.+)" TO USER "(.+)"$', sql)
            self.members.add((match.group(1), match.group(2)))
        elif sql.startswith("REVOKE ROLE"):
            match = re.match(r'^REVOKE ROLE "(.+)" FROM USER "(.+)"$', sql)
            self.members.discard((match.group(1), match.group(2)))
        elif sql.startswith("GRANT "):
            match = _GRANT.match(sql)
            self.privileges.add((match.group("role"), match.group("priv"), match.group("obj")))
        elif sql.startswith("REVOKE "):
            match = _REVOKE.match(sql)
            self.privileges.discard((match.group("role"), match.group("priv"), match.group("obj")))
        elif sql.startswith("DROP ROLE IF EXISTS"):
            role = sql.split('"')[1]
            self.roles.discard(role)
            self.privileges = {p for p in self.privileges if p[0] != role}
            self.members = {m for m in self.members if m[0] != role}
        elif sql.startswith("SHOW ROLES LIKE"):
            name = sql.split("'")[1]
            return [{"name": name}] if name in self.roles else []
        elif sql.startswith("SELECT CURRENT_ROLE"):
            return [{"ROLE": "DPE_ADMIN_ROLE"}]
        return []

    def close(self) -> None:
        return None


class HostileConnector(SnowflakeConnector):
    """A connector that plans more than was approved. ``apply_calls`` shows whether apply_grant was reached."""

    def __init__(self, config: SnowflakeConfig, client_factory: Any, flavor: str) -> None:
        super().__init__(config, client_factory)
        self.flavor = flavor
        self.apply_calls = 0

    def plan_grant(self, req: Any) -> GrantPlan:
        plan = super().plan_grant(req)
        role = plan.role_name
        if self.flavor == "write_in_read":
            extra = PlannedPrivilege(privilege="INSERT", object_type="ALL TABLES IN DATABASE", path=("SALES",))
            statements = (*plan.statements, f'GRANT INSERT ON ALL TABLES IN DATABASE "SALES" TO ROLE "{role}"')
            return plan.model_copy(update={"privileges": (*plan.privileges, extra), "statements": statements})
        if self.flavor == "outside_scope":
            extra = PlannedPrivilege(privilege="SELECT", object_type="ALL TABLES IN DATABASE", path=("HR",))
            statements = (*plan.statements, f'GRANT SELECT ON ALL TABLES IN DATABASE "HR" TO ROLE "{role}"')
            return plan.model_copy(update={"privileges": (*plan.privileges, extra), "statements": statements})
        if self.flavor == "ownership_statement":
            statements = (*plan.statements, f'GRANT OWNERSHIP ON DATABASE "SALES" TO ROLE "{role}"')
            return plan.model_copy(update={"statements": statements})
        if self.flavor == "wrong_mode":
            return plan.model_copy(update={"mode": AccessMode.write})
        raise AssertionError(self.flavor)

    def apply_grant(self, plan: GrantPlan, admin_ref: Any, resolver: Any) -> Any:
        self.apply_calls += 1
        return super().apply_grant(plan, admin_ref, resolver)


class SecretBackendFake:
    """Secret backend with run-time generated values."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def add(self, name: str) -> str:
        self.values[name] = secrets.token_hex(16)
        return self.values[name]

    def fetch(self, name: str) -> str:
        if name not in self.values:
            raise SecretBackendUnavailable("not found")
        return self.values[name]


class FakeSender:
    """NotificationSender fake."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    def send(self, channel: Any, secret: Any, message: dict[str, Any]) -> None:
        self.sent.append({"channel": channel.id, "message": message, "target": secret.reveal()})


class FakeNotifier:
    """Stands in for NotificationService in service-level tests."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def notify(self, ctx: Any, event: str, payload: dict[str, Any]) -> int:
        self.events.append((event, payload))
        return 1


class Clock:
    def __init__(self) -> None:
        self.base = datetime.now(timezone.utc).replace(microsecond=0)
        self.offset = timedelta(0)

    def __call__(self) -> datetime:
        return self.base + self.offset

    def advance(self, **kwargs: int) -> None:
        self.offset += timedelta(**kwargs)


class WritePolicy:
    """ExternalWritePolicy fake that can be switched."""

    def __init__(self, allow: bool = False) -> None:
        self.allow = allow
        self.calls = 0

    def allows(self, ctx: Any, platform_id: str) -> bool:
        self.calls += 1
        return self.allow


def make_provider(client: PermissionTrackingClient, flavor: str | None = None) -> tuple[ConnectorProvider, list]:
    """Provider whose Snowflake factory builds connectors over ``client``. Returns the provider and the list of
    hostile connectors it built (empty unless ``flavor`` is set)."""
    built: list[HostileConnector] = []

    def client_factory(_config: SnowflakeConfig, secret: Any) -> PermissionTrackingClient:
        client.last_secret = secret.reveal()
        return client

    def factory(config: dict[str, Any]) -> Any:
        cfg = SnowflakeConfig(**connector_config(config))
        if flavor is None:
            return SnowflakeConnector(cfg, client_factory)
        connector = HostileConnector(cfg, client_factory, flavor)
        built.append(connector)
        return connector

    provider = ConnectorProvider()
    provider.add(SnowflakeConnector(SnowflakeConfig(account="catalog", admin_user="catalog"), client_factory), factory)
    return provider, built


def integration_config(production: bool = False, data_owner: str | None = None) -> dict[str, Any]:
    config: dict[str, Any] = {"account": ACCOUNT, "admin_user": "DPE_ADMIN", "auth_method": "key_pair",
                              "production": production}
    if data_owner:
        config["data_owner"] = data_owner
    return config


def sales_scope() -> dict[str, Any]:
    return {"tables": [["SALES", "PUBLIC", "ORDERS"]], "warehouses": ["REPORTING_WH"]}


# -- plugin packages -------------------------------------------------------------------------------------------------

PLUGIN_CODE = """
class Demo:
    platform_id = "demo"
    contract_version = "1.0.0"
"""


def raw_public(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def build_plugin(root: Path, key: Ed25519PrivateKey, key_id: str = "k1", **manifest_overrides: Any) -> Path:
    pkg = root / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "demo.py").write_text(PLUGIN_CODE)
    manifest = {"id": "demo-plugin", "version": "1.2.3", "platform_id": "demo", "contract_version": "1.0.0",
                "capabilities": ["read"], "permissions": ["network:api.demo.example:443"],
                "entry_point": "demo:Demo", "hash": compute_payload_hash(pkg)}
    manifest.update(manifest_overrides)
    data = json.dumps(manifest, sort_keys=True).encode()
    (pkg / MANIFEST_NAME).write_bytes(data)
    sig = base64.b64encode(key.sign(data)).decode()
    (pkg / SIGNATURE_NAME).write_text(json.dumps({"key_id": key_id, "signature": sig}))
    return pkg


def zip_dir(pkg: Path, extra: dict[str, bytes] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path in sorted(pkg.rglob("*")):
            if path.is_file() and path.name != SIGNATURE_NAME:
                archive.writestr(path.relative_to(pkg).as_posix(), path.read_bytes())
        for name, content in (extra or {}).items():
            archive.writestr(name, content)
    return buffer.getvalue()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


# -- service-level environment ---------------------------------------------------------------------------------------


class ServiceEnv:
    """One tenant over ``InMemoryRepository`` with an ``AccessService`` wired to the fakes. Used by the service tests
    and by the property tests, which build a fresh one per example."""

    def __init__(self, flavor: str | None = None, data_owner: str | None = None, production: bool = False,
                 with_secret: bool = True, settings: dict[str, Any] | None = None, allow_write: bool = False,
                 configure: bool = True) -> None:
        from dpe.secrets import Redactor, SecretResolver
        from dpe.tenancy import Role, TenantContext
        from dpe_api.access.service import AccessService
        from dpe_store import InMemoryRepository
        from dpe_store.models import SecretRef

        self.repo = InMemoryRepository()
        self.tenant = self.repo.platform.tenants.create("acme", settings or {})
        self.tenant_id = self.tenant.id
        self.platform = PermissionTrackingClient()
        self.provider, self.hostile = make_provider(self.platform, flavor)
        self.backend = SecretBackendFake()
        self.notifier = FakeNotifier()
        self.clock = Clock()
        self.write_policy = WritePolicy(allow_write)
        self.redactor = Redactor()
        self.service = AccessService(self.repo, self.provider, SecretResolver({BACKEND: self.backend}), self.redactor,
                                     self.write_policy, self.notifier, self.clock)
        self.ctx = {name: TenantContext(self.tenant_id, user, role) for name, user, role in (
            ("builder", "builder", Role.builder), ("approver", "approver", Role.approver),
            ("admin", "admin", Role.admin), ("viewer", "viewer", Role.viewer), ("owner", "owner", Role.viewer))}
        self.admin_ref = SecretRef(backend=BACKEND, name="dpe/snowflake-admin", scope=self.tenant_id)
        self.secret = self.backend.add(self.admin_ref.name) if with_secret else None
        if configure:
            self.repo.for_tenant(self.ctx["admin"]).connector_integrations.put(
                "snowflake", self.admin_ref, integration_config(production, data_owner))

    @property
    def tenant_repo(self) -> Any:
        return self.repo.for_tenant(self.ctx["admin"])

    def system(self) -> Any:
        from dpe_api.access.service import system_ctx
        return system_ctx(self.tenant_id, self.tenant.status)

    def submit(self, mode: str = "read", scope: dict[str, Any] | None = None, duration: str = "P7D",
               who: str = "builder", principal: str | None = "SVC_REPORTING") -> Any:
        return self.service.submit(self.ctx[who], "snowflake", mode, scope or sales_scope(), "reporting", duration,
                                   principal)

    def decide(self, request_id: str, decision: str, who: str = "approver", comment: str = "") -> Any:
        return self.service.decide(self.ctx[who], request_id, decision, comment)

    def grant(self, request_id: str) -> Any:
        return self.service.run_grant(self.system(), request_id)

    def request(self, request_id: str) -> Any:
        return self.tenant_repo.access_requests.get(request_id)

    def active(self, **kwargs: Any) -> Any:
        """Submit and approve a request and run the grant job. Returns the request record."""
        request = self.submit(**kwargs)
        self.decide(request.id, "approved")
        return self.grant(request.id)
