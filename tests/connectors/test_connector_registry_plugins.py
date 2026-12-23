from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from hypothesis import given, settings, strategies as st

from dpe_connectors.plugins import MANIFEST_NAME, SIGNATURE_NAME, PluginLoader, PluginRejected, compute_payload_hash
from dpe_connectors.registry import ConnectorRegistry
from dpe_connectors.snowflake import SnowflakeConfig, SnowflakeConnector

from fakes import FakeSnowflakeClient

PLUGIN_CODE = """
from dpe_connectors.models import ConnectorCapabilities

class Demo:
    platform_id = "demo"
    contract_version = "1.0.0"
    def capabilities(self):
        return ConnectorCapabilities(access_modes=("read",), scope_types=("table",), auth_methods=("oauth",))
    def verify(self, admin_ref, resolver): ...
    def plan_grant(self, req): ...
    def apply_grant(self, plan, admin_ref, resolver): ...
    def revoke_grant(self, grant, admin_ref, resolver): ...
    def health(self, grant): ...
    def usage_telemetry(self, grant, since): ...
"""


def _raw_pub(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def make_package(root: Path, key: Ed25519PrivateKey, **overrides) -> Path:
    pkg = root / "pkg"
    pkg.mkdir()
    (pkg / "demo.py").write_text(PLUGIN_CODE)
    manifest = {
        "id": "demo-plugin", "version": "1.2.3", "platform_id": "demo", "contract_version": "1.0.0",
        "capabilities": ["read"], "permissions": ["network:api.demo.example:443"], "entry_point": "demo:Demo",
        "hash": compute_payload_hash(pkg),
    }
    manifest.update(overrides)
    data = json.dumps(manifest, sort_keys=True).encode()
    (pkg / MANIFEST_NAME).write_bytes(data)
    sig = base64.b64encode(key.sign(data)).decode()
    (pkg / SIGNATURE_NAME).write_text(json.dumps({"key_id": "k1", "signature": sig}))
    return pkg


@pytest.fixture
def key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.generate()


def _loader(key: Ed25519PrivateKey) -> PluginLoader:
    return PluginLoader({"k1": _raw_pub(key)})


def _snowflake() -> SnowflakeConnector:
    config = SnowflakeConfig(account="acme", admin_user="DPE_ADMIN")
    return SnowflakeConnector(config, lambda c, s: FakeSnowflakeClient())


def test_valid_plugin_loads_and_registers(tmp_path: Path, key: Ed25519PrivateKey) -> None:
    registry = ConnectorRegistry()
    _loader(key).load(make_package(tmp_path, key), registry)
    assert [i.platform_id for i in registry.list()] == ["demo"]


def test_tampered_code_is_rejected(tmp_path: Path, key: Ed25519PrivateKey) -> None:
    pkg = make_package(tmp_path, key)
    (pkg / "demo.py").write_text(PLUGIN_CODE + "\nimport os\n")
    with pytest.raises(PluginRejected) as exc:
        _loader(key).install(pkg)
    assert exc.value.check == "hash"
    assert exc.value.code == "plugin_rejected"


def test_tampered_manifest_is_rejected(tmp_path: Path, key: Ed25519PrivateKey) -> None:
    pkg = make_package(tmp_path, key)
    data = json.loads((pkg / MANIFEST_NAME).read_text())
    data["capabilities"] = ["read", "write"]
    (pkg / MANIFEST_NAME).write_text(json.dumps(data))
    with pytest.raises(PluginRejected) as exc:
        _loader(key).install(pkg)
    assert exc.value.check == "signature"


def test_untrusted_key_is_rejected(tmp_path: Path, key: Ed25519PrivateKey) -> None:
    pkg = make_package(tmp_path, key)
    with pytest.raises(PluginRejected) as exc:
        PluginLoader({"k1": _raw_pub(Ed25519PrivateKey.generate())}).install(pkg)
    assert exc.value.check == "signature"
    with pytest.raises(PluginRejected):
        PluginLoader({}).install(pkg)


def test_missing_signature_is_rejected(tmp_path: Path, key: Ed25519PrivateKey) -> None:
    pkg = make_package(tmp_path, key)
    (pkg / SIGNATURE_NAME).unlink()
    with pytest.raises(PluginRejected) as exc:
        _loader(key).install(pkg)
    assert exc.value.check == "signature"


@pytest.mark.parametrize("perm", ["filesystem:/etc", "network:*", "network:https://x.example", "exec:sh", "network:"])
def test_disallowed_permissions_are_rejected(tmp_path: Path, key: Ed25519PrivateKey, perm: str) -> None:
    pkg = make_package(tmp_path, key, permissions=["network:api.demo.example", perm])
    with pytest.raises(PluginRejected) as exc:
        _loader(key).install(pkg)
    assert exc.value.check == "permissions"


@pytest.mark.parametrize(
    "override",
    [{"version": "1"}, {"hash": "sha256:abc"}, {"entry_point": "../x:Y"}, {"capabilities": ["admin"]}, {"extra": 1}],
)
def test_invalid_manifest_schema_is_rejected(tmp_path: Path, key: Ed25519PrivateKey, override: dict) -> None:
    pkg = make_package(tmp_path, key, **override)
    with pytest.raises(PluginRejected) as exc:
        _loader(key).install(pkg)
    assert exc.value.check == "manifest_schema"


def test_wrong_contract_major_is_rejected(tmp_path: Path, key: Ed25519PrivateKey) -> None:
    pkg = make_package(tmp_path, key, contract_version="2.0.0")
    with pytest.raises(PluginRejected) as exc:
        _loader(key).install(pkg)
    assert exc.value.check == "contract_version"


def test_manifest_platform_mismatch_is_rejected_at_load(tmp_path: Path, key: Ed25519PrivateKey) -> None:
    pkg = make_package(tmp_path, key, platform_id="other")
    with pytest.raises(PluginRejected) as exc:
        _loader(key).load(pkg, ConnectorRegistry())
    assert exc.value.check == "entry_point"


@settings(max_examples=100)
@given(st.sets(st.sampled_from(["snowflake", "databricks", "bigquery", "redshift"]), min_size=0))
def test_registry_round_trip(ids: set[str]) -> None:
    registry = ConnectorRegistry()
    connectors = {}
    for pid in ids:
        c = _snowflake()
        c.platform_id = pid  # type: ignore[misc]
        registry.register(c)
        connectors[pid] = c
    assert {i.platform_id for i in registry.list()} == ids
    for pid, c in connectors.items():
        assert registry.get(pid) is c


def test_registry_rejects_duplicates_and_unknown() -> None:
    registry = ConnectorRegistry()
    registry.register(_snowflake())
    with pytest.raises(ValueError):
        registry.register(_snowflake())
    with pytest.raises(KeyError):
        registry.get("nope")
    with pytest.raises(TypeError):
        registry.register(object())  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "perm", ["network:api.demo.example:0", "network:api.demo.example:65536", "network:api.demo.example:99999",
             "network:api.demo.example:080", "network:api.demo.example:443\n"]
)
def test_permission_ports_outside_range_are_rejected(tmp_path: Path, key: Ed25519PrivateKey, perm: str) -> None:
    pkg = make_package(tmp_path, key, permissions=[perm])
    with pytest.raises(PluginRejected) as exc:
        _loader(key).install(pkg)
    assert exc.value.check == "permissions"


@pytest.mark.parametrize("perm", ["network:api.demo.example:1", "network:api.demo.example:65535"])
def test_permission_port_boundaries_are_accepted(tmp_path: Path, key: Ed25519PrivateKey, perm: str) -> None:
    pkg = make_package(tmp_path, key, permissions=[perm])
    _loader(key).install(pkg)
