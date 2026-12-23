"""Connector plugin install: ``POST /v1/connector-plugins``.

The body is JSON with the zip package and the detached signature file, both base64 (``python-multipart`` is not a
dependency). The package is extracted safely into a temporary directory and checked with ``PluginLoader.install``
only. ``PluginLoader.load`` imports plugin code and runs in the worker sandbox, never in the API process.
"""
from __future__ import annotations

import base64
import binascii
import io
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from dpe.tenancy import TenantContext
from dpe_api.access.dependencies import get_plugin_trusted_keys
from dpe_api.dependencies import get_repository
from dpe_api.guards import Permission, check_body_tenant, require
from dpe_connectors.plugins import SIGNATURE_NAME, PluginLoader, PluginRejected

router = APIRouter(prefix="/v1")

MAX_PACKAGE_BYTES = 5 * 1024 * 1024
MAX_UNPACKED_BYTES = 20 * 1024 * 1024
MAX_FILES = 200
MAX_SIGNATURE_BYTES = 4096


class PluginUpload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    package_b64: str = Field(min_length=1, max_length=8 * 1024 * 1024)
    signature_b64: str = Field(min_length=1, max_length=16 * 1024)
    tenant_id: str | None = None


def _decode(value: str, check: str, limit: int) -> bytes:
    try:
        data = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise PluginRejected(check, "not valid base64") from None
    if len(data) > limit:
        raise PluginRejected(check, "too large")
    return data


def extract_package(data: bytes, target: Path) -> None:
    """Extract a zip without trusting its names: no absolute paths, no ``..``, no symlinks, size and count caps."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise PluginRejected("package", "not a valid zip archive") from None
    with archive:
        members = [m for m in archive.infolist() if not m.is_dir()]
        if len(members) > MAX_FILES or sum(m.file_size for m in members) > MAX_UNPACKED_BYTES:
            raise PluginRejected("package", "package is too large")
        root = target.resolve()
        for member in members:
            name = member.filename
            path = PurePosixPath(name)
            if (name.startswith(("/", "\\")) or "\\" in name or "\x00" in name or path.is_absolute()
                    or ".." in path.parts or (path.parts and ":" in path.parts[0])):
                raise PluginRejected("path_traversal", "package contains an unsafe path")
            if stat.S_ISLNK(member.external_attr >> 16):
                raise PluginRejected("path_traversal", "package contains a symbolic link")
            destination = (root / Path(*path.parts)).resolve()
            if root not in destination.parents:
                raise PluginRejected("path_traversal", "package contains an unsafe path")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source:
                content = source.read(member.file_size + 1)
            if len(content) != member.file_size:
                raise PluginRejected("package", "package is corrupt")
            destination.write_bytes(content)


@router.post("/connector-plugins", status_code=status.HTTP_201_CREATED)
def install_plugin(payload: PluginUpload, ctx: TenantContext = Depends(require(Permission.admin)),
                   repo=Depends(get_repository),
                   trusted_keys: Mapping[str, bytes] = Depends(get_plugin_trusted_keys)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    tenant_repo = repo.for_tenant(ctx)
    try:
        package = _decode(payload.package_b64, "package", MAX_PACKAGE_BYTES)
        signature = _decode(payload.signature_b64, "signature", MAX_SIGNATURE_BYTES)
        with tempfile.TemporaryDirectory(prefix="dpe-plugin-") as tmp:
            target = Path(tmp)
            extract_package(package, target)
            (target / SIGNATURE_NAME).write_bytes(signature)
            manifest = PluginLoader(trusted_keys).install(target)
    except PluginRejected as exc:
        tenant_repo.audit.append("connector_plugin.rejected", "connector_plugin", "-", {"check": exc.check})
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"code": exc.code, "check": exc.check, "message": exc.detail}) from None
    record = tenant_repo.connector_plugins.record(manifest.id, manifest.platform_id, manifest.version,
                                                  manifest.model_dump(mode="json"), True)
    return {"id": record.plugin_id, "platform_id": record.platform_id, "version": record.version,
            "manifest": record.manifest, "signature_valid": record.signature_valid,
            "installed_at": record.created_at.isoformat()}
