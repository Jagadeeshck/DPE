"""Property 45: plugin manifest and signature validation."""
from __future__ import annotations

import base64
import json
import re
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from hypothesis import HealthCheck, given, settings, strategies as st

from dpe_connectors.plugins import MANIFEST_NAME, SIGNATURE_NAME, PluginLoader, PluginRejected, compute_payload_hash

TRUSTED = Ed25519PrivateKey.generate()
UNTRUSTED = Ed25519PrivateKey.generate()
KEY_ID = "trusted-1"
TRUSTED_RAW = TRUSTED.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
LOADER = PluginLoader({KEY_ID: TRUSTED_RAW})
SLOW = settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])

IDS = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,40}", fullmatch=True)
PLATFORMS = st.from_regex(r"[a-z][a-z0-9_-]{0,30}", fullmatch=True)
VERSIONS = st.builds(lambda a, b, c: f"{a}.{b}.{c}", *[st.integers(min_value=0, max_value=999)] * 3)
HOSTS = st.from_regex(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,20}[A-Za-z0-9])?", fullmatch=True)
GOOD_PERMISSIONS = st.builds(lambda host, port: f"network:{host}" + (f":{port}" if port else ""), HOSTS,
                             st.one_of(st.just(""), st.integers(min_value=1, max_value=65535).map(str)))
BAD_PERMISSIONS = st.one_of(
    st.sampled_from(["filesystem:/etc", "network:*", "network:https://x.example", "exec:sh", "network:", "network",
                     "net:host", "Network:host", "network:host/path", "network: host", "network:-host",
                     "network:host:1:2", "network:host\n", "network:\u0663.example:\u0664\u0665", "*", ""]),
    st.text(max_size=20).filter(lambda s: not re.fullmatch(r"network:[A-Za-z0-9][A-Za-z0-9.-]*", s)),
)
FILES = st.dictionaries(st.from_regex(r"[a-z][a-z0-9_]{0,10}\.py", fullmatch=True), st.binary(max_size=60),
                        min_size=1, max_size=4)
ALLOWED_PERMISSION = re.compile(r"network:[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?")


def _manifest(files: dict[str, bytes], root: Path, **overrides) -> dict:
    for name, content in files.items():
        (root / name).write_bytes(content)
    manifest = {
        "id": "demo-plugin", "version": "1.2.3", "platform_id": "demo", "contract_version": "1.0.0",
        "capabilities": ["read"], "permissions": ["network:api.demo.example:443"], "entry_point": "demo:Demo",
        "hash": compute_payload_hash(root),
    }
    manifest.update(overrides)
    return manifest


def _write(root: Path, manifest: dict, key: Ed25519PrivateKey = TRUSTED, key_id: str = KEY_ID,
           raw: bytes | None = None) -> bytes:
    data = raw if raw is not None else json.dumps(manifest, sort_keys=True).encode()
    (root / MANIFEST_NAME).write_bytes(data)
    signature = base64.b64encode(key.sign(data)).decode()
    (root / SIGNATURE_NAME).write_text(json.dumps({"key_id": key_id, "signature": signature}))
    return data


def _outcome(root: Path) -> str | None:
    """None when accepted, otherwise the name of the failed check."""
    try:
        LOADER.install(root)
    except PluginRejected as rejected:
        return rejected.check
    return None


def _package(files, **overrides):
    """Context-managed package directory holding a signed, valid plugin unless ``overrides`` say otherwise."""
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    manifest = _manifest(files, root, **overrides)
    return tmp, root, manifest


# Feature: dpe-multitenant-platform, Property 45: Plugin manifest and signature validation
@SLOW
@given(files=FILES, plugin_id=IDS, platform=PLATFORMS, version=VERSIONS,
       capabilities=st.lists(st.sampled_from(["read", "write"]), unique=True, max_size=2),
       permissions=st.lists(GOOD_PERMISSIONS, max_size=4, unique=True))
def test_a_conforming_signed_untouched_plugin_is_accepted(files, plugin_id, platform, version, capabilities,
                                                          permissions):
    tmp, root, manifest = _package(files, id=plugin_id, platform_id=platform, version=version,
                                   capabilities=capabilities, permissions=permissions)
    with tmp:
        _write(root, manifest)
        accepted = LOADER.install(root)
        assert (accepted.id, accepted.platform_id, accepted.version) == (plugin_id, platform, version)
        assert list(accepted.permissions) == permissions


# Feature: dpe-multitenant-platform, Property 45: Plugin manifest and signature validation
@SLOW
@given(files=FILES, permissions=st.lists(st.one_of(GOOD_PERMISSIONS, BAD_PERMISSIONS), max_size=4))
def test_plugin_is_accepted_only_when_every_permission_is_an_allowed_network_endpoint(files, permissions):
    tmp, root, manifest = _package(files, permissions=permissions)
    with tmp:
        _write(root, manifest)
        outcome = _outcome(root)
        if all(ALLOWED_PERMISSION.fullmatch(p) for p in permissions):
            assert outcome is None
        else:
            assert outcome == "permissions"


# Feature: dpe-multitenant-platform, Property 45: Plugin manifest and signature validation
@SLOW
@given(files=FILES, field=st.sampled_from(["id", "version", "platform_id", "entry_point", "hash", "contract_version"]),
       junk=st.sampled_from(["\n", " ", "\r\n", "\u0663", "/", "\x00", "*"]))
def test_manifest_fields_that_break_the_schema_are_rejected(files, field, junk):
    tmp, root, manifest = _package(files)
    with tmp:
        manifest[field] = manifest[field] + junk
        _write(root, manifest)
        assert _outcome(root) in {"manifest_schema", "contract_version"}


# Feature: dpe-multitenant-platform, Property 45: Plugin manifest and signature validation
@SLOW
@given(files=FILES, drop=st.sampled_from(["id", "version", "platform_id", "contract_version", "capabilities",
                                          "permissions", "entry_point", "hash"]),
       extra=st.from_regex(r"[a-z]{3,10}", fullmatch=True).filter(
           lambda k: k not in {"id", "version", "platform_id", "contract_version", "capabilities", "permissions",
                               "entry_point", "hash"}))
def test_missing_and_unknown_manifest_fields_are_rejected(files, drop, extra):
    tmp, root, manifest = _package(files)
    with tmp:
        without = {k: v for k, v in manifest.items() if k != drop}
        _write(root, without)
        assert _outcome(root) == "manifest_schema"
        _write(root, {**manifest, extra: "x"})
        assert _outcome(root) == "manifest_schema"


# Feature: dpe-multitenant-platform, Property 45: Plugin manifest and signature validation
@SLOW
@given(files=FILES, signer=st.sampled_from(["untrusted", "unknown_key_id", "garbage", "missing"]))
def test_a_signature_that_does_not_verify_against_a_trusted_key_is_rejected(files, signer):
    tmp, root, manifest = _package(files)
    with tmp:
        if signer == "untrusted":
            _write(root, manifest, key=UNTRUSTED)
        elif signer == "unknown_key_id":
            _write(root, manifest, key_id="other")
        elif signer == "garbage":
            _write(root, manifest)
            (root / SIGNATURE_NAME).write_text("not json")
        else:
            _write(root, manifest)
            (root / SIGNATURE_NAME).unlink()
        assert _outcome(root) == "signature"


# Feature: dpe-multitenant-platform, Property 45: Plugin manifest and signature validation
@SLOW
@given(files=FILES, position=st.integers(min_value=0, max_value=10_000), replacement=st.integers(0, 255),
       trailing=st.sampled_from(["", " ", "\n"]))
def test_any_modification_of_the_signed_manifest_is_rejected(files, position, replacement, trailing):
    tmp, root, manifest = _package(files)
    with tmp:
        data = _write(root, manifest)
        mutated = bytearray(data)
        if trailing:
            mutated += trailing.encode()
        else:
            mutated[position % len(mutated)] = replacement
        if bytes(mutated) == data:
            return
        (root / MANIFEST_NAME).write_bytes(bytes(mutated))  # the signature still covers the original bytes
        assert _outcome(root) is not None


# Feature: dpe-multitenant-platform, Property 45: Plugin manifest and signature validation
@SLOW
@given(files=FILES, change=st.sampled_from(["edit", "add", "delete", "rename"]), data=st.data())
def test_any_modification_of_the_package_is_rejected(files, change, data):
    tmp, root, manifest = _package(files)
    with tmp:
        _write(root, manifest)
        assert _outcome(root) is None
        name = data.draw(st.sampled_from(sorted(files)))
        if change == "edit":
            (root / name).write_bytes(files[name] + data.draw(st.binary(min_size=1, max_size=5)))
        elif change == "add":
            (root / "extra.txt").write_bytes(data.draw(st.binary(max_size=5)))
        elif change == "delete":
            (root / name).unlink()
            if len(files) == 1:
                return  # an empty payload is a different package, covered by the hash of the empty directory
        else:
            (root / name).rename(root / ("renamed_" + name))
        assert _outcome(root) == "hash"


# Feature: dpe-multitenant-platform, Property 45: Plugin manifest and signature validation
@SLOW
@given(files=FILES, field=st.sampled_from(["version", "contract_version"]),
       value=st.sampled_from(["\u0661.\u0662.\u0663", "\uff11.\uff10.\uff10", "1.0", "1", "v1.0.0", "1.0.0.0", ""]))
def test_versions_must_be_ascii_semver(files, field, value):
    tmp, root, manifest = _package(files)
    with tmp:
        manifest[field] = value
        _write(root, manifest)
        assert _outcome(root) in {"manifest_schema", "contract_version"}
