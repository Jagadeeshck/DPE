"""Connector plugin manifest validation, signature verification and loading.

Package layout: a directory with ``manifest.json``, a detached signature ``manifest.json.sig`` (JSON with ``key_id``
and base64 ``signature``, Ed25519 over the exact bytes of ``manifest.json``) and the plugin code. The manifest ``hash``
is ``sha256:`` over every other file (sorted relative path and content), so the signature covers the code too.

``PluginLoader.install`` only verifies. ``PluginLoader.load`` imports plugin code and must run in the worker sandbox,
never in the API process.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from dpe_connectors.models import CONTRACT_VERSION, AccessMode
from dpe_connectors.registry import ConnectorRegistry

MANIFEST_NAME = "manifest.json"
SIGNATURE_NAME = "manifest.json.sig"

_SEMVER_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?\Z")
_PLATFORM_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}\Z")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_PERMISSION_RE = re.compile(r"^network:[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?\Z")


def _permission_allowed(permission: str) -> bool:
    """Shape check plus a port in 1..65535 (no leading zero) when a port is declared."""
    match = _PERMISSION_RE.match(permission)
    if match is None:
        return False
    head, _, tail = permission.rpartition(":")
    if head != "network" and tail.isdigit():
        return not tail.startswith("0") and 1 <= int(tail) <= 65535
    return True


_ENTRY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*:[A-Za-z_][A-Za-z0-9_]*\Z")
_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}\Z")


class PluginRejected(Exception):
    """Install refused (HTTP 422 ``plugin_rejected``). ``check`` names the failed check."""

    code = "plugin_rejected"

    def __init__(self, check: str, detail: str) -> None:
        super().__init__(f"plugin_rejected: {check}: {detail}")
        self.check = check
        self.detail = detail


class PluginManifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    version: str
    platform_id: str
    contract_version: str
    capabilities: tuple[AccessMode, ...]
    permissions: tuple[str, ...]
    entry_point: str
    hash: str

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not _ID_RE.match(v):
            raise ValueError("invalid id")
        return v

    @field_validator("version", "contract_version")
    @classmethod
    def _version(cls, v: str) -> str:
        if not _SEMVER_RE.match(v):
            raise ValueError("version must be semver")
        return v

    @field_validator("platform_id")
    @classmethod
    def _platform(cls, v: str) -> str:
        if not _PLATFORM_RE.match(v):
            raise ValueError("invalid platform_id")
        return v

    @field_validator("entry_point")
    @classmethod
    def _entry(cls, v: str) -> str:
        if not _ENTRY_RE.match(v):
            raise ValueError("entry_point must be module:Class")
        return v

    @field_validator("hash")
    @classmethod
    def _hash(cls, v: str) -> str:
        if not _HASH_RE.match(v):
            raise ValueError("hash must be sha256:<64 hex>")
        return v


def compute_payload_hash(package_dir: Path) -> str:
    """Digest of every file except the manifest and signature. Symlinks are refused."""
    digest = hashlib.sha256()
    skip = {package_dir / MANIFEST_NAME, package_dir / SIGNATURE_NAME}
    files = sorted(p for p in package_dir.rglob("*") if p not in skip)
    for path in files:
        if path.is_symlink():
            raise PluginRejected("hash", f"symlink not allowed: {path.relative_to(package_dir)}")
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(package_dir).as_posix().encode()
        content = path.read_bytes()
        digest.update(len(rel).to_bytes(4, "big") + rel + len(content).to_bytes(8, "big") + content)
    return "sha256:" + digest.hexdigest()


class PluginLoader:
    def __init__(self, trusted_keys: Mapping[str, bytes]) -> None:
        """``trusted_keys`` maps key id to a raw 32-byte Ed25519 public key."""
        self._keys: dict[str, Ed25519PublicKey] = {
            key_id: Ed25519PublicKey.from_public_bytes(raw) for key_id, raw in trusted_keys.items()
        }

    def install(self, package_dir: Path) -> PluginManifest:
        """Verify manifest schema, permissions, signature and payload hash. Raises ``PluginRejected``."""
        manifest_path = package_dir / MANIFEST_NAME
        sig_path = package_dir / SIGNATURE_NAME
        if not manifest_path.is_file():
            raise PluginRejected("manifest_schema", "manifest.json missing")
        manifest_bytes = manifest_path.read_bytes()
        manifest = self._parse_manifest(manifest_bytes)
        if manifest.contract_version.split(".", 1)[0] != CONTRACT_VERSION.split(".", 1)[0]:
            raise PluginRejected("contract_version", f"need {CONTRACT_VERSION}, got {manifest.contract_version}")
        bad = [p for p in manifest.permissions if not _permission_allowed(p)]
        if bad:
            raise PluginRejected("permissions", f"not allowed: {', '.join(sorted(bad))}")
        self._verify_signature(manifest_bytes, sig_path)
        if compute_payload_hash(package_dir) != manifest.hash:
            raise PluginRejected("hash", "payload does not match manifest hash")
        return manifest

    def load(self, package_dir: Path, registry: ConnectorRegistry) -> PluginManifest:
        """Verify again, import the entry point from the package and register it. Worker sandbox only."""
        manifest = self.install(package_dir)
        module_name, class_name = manifest.entry_point.split(":")
        module_path = package_dir.joinpath(*module_name.split("."))
        file = module_path.with_suffix(".py")
        if not file.is_file():
            file = module_path / "__init__.py"
        if not file.is_file():
            raise PluginRejected("entry_point", f"module not found: {module_name}")
        unique = f"dpe_plugin_{manifest.id}_{manifest.hash[7:19]}"
        spec = importlib.util.spec_from_file_location(unique, file)
        if spec is None or spec.loader is None:
            raise PluginRejected("entry_point", f"cannot import {module_name}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[unique] = module
        try:
            spec.loader.exec_module(module)
            connector = getattr(module, class_name)()
        except Exception as exc:  # noqa: BLE001 - plugin code is untrusted
            sys.modules.pop(unique, None)
            raise PluginRejected("entry_point", f"{type(exc).__name__} while loading {manifest.entry_point}") from None
        if connector.platform_id != manifest.platform_id or connector.contract_version != manifest.contract_version:
            raise PluginRejected("entry_point", "connector does not match its manifest")
        registry.register(connector)
        return manifest

    @staticmethod
    def _parse_manifest(data: bytes) -> PluginManifest:
        try:
            return PluginManifest.model_validate(json.loads(data))
        except (ValueError, ValidationError) as exc:
            fields = ""
            if isinstance(exc, ValidationError):
                fields = ", ".join(sorted({".".join(str(x) for x in e["loc"]) for e in exc.errors()}))
            raise PluginRejected("manifest_schema", fields or "invalid JSON") from None

    def _verify_signature(self, manifest_bytes: bytes, sig_path: Path) -> None:
        if not sig_path.is_file():
            raise PluginRejected("signature", "signature file missing")
        try:
            doc = json.loads(sig_path.read_bytes())
            key_id = doc["key_id"]
            signature = base64.b64decode(doc["signature"], validate=True)
        except (ValueError, KeyError, TypeError, binascii.Error):
            raise PluginRejected("signature", "signature file malformed") from None
        key = self._keys.get(key_id) if isinstance(key_id, str) else None
        if key is None:
            raise PluginRejected("signature", "signing key is not trusted")
        try:
            key.verify(signature, manifest_bytes)
        except InvalidSignature:
            raise PluginRejected("signature", "signature does not verify") from None
