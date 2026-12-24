"""Thin adapter that lets the YAML-driven ``dpe`` CLI use the platform's ProviderRegistry and StateBackend.

The CLI runs locally as the single default tenant. Component validation and the ``dpe_*`` tags come from the same
``ProviderAdapter`` the control plane uses. State goes through the ``StateBackend`` interface using the
``platform_managed`` strategy, which the contract allows only in local development mode. Provider placement inputs
the adapters do not model (VPC, subnets, resource names) still come from ``dpe.tfvars``.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from dpe.config import DPEConfigError
from dpe.tenancy import DEFAULT_TENANT_ID
from dpe.tfvars import build_tfvars
from dpe_providers import default_registry
from dpe_providers.contract import ComponentSpec, ComponentType, RenderContext
from dpe_state import (
    LockHandle, LockUnavailableError, ModePolicy, PlatformManagedBackend, StateBackend,
)
from dpe_store.models import StateBackendRecord, StateBackendStatus, StateBackendStrategy

# Fixed ids: the CLI deploys one project and one environment per working directory.
CLI_PROJECT_ID = "00000000-0000-4000-8000-0000000000c1"
CLI_ENVIRONMENT_ID = "00000000-0000-4000-8000-0000000000e1"
CLI_ACCOUNT_ID = "00000000-0000-4000-8000-0000000000a1"
STATE_FILE = "terraform.tfstate"  # Terraform's default local state file, so existing CLI state is still found
LOCK_FILE = ".dpe-state.lock"
BACKEND_FILE = "backend.tf.json"

_COMPONENT_BY_PLATFORM = {
    "kafka": ComponentType.streaming,
    "rdbms": ComponentType.rdbms,
    "elasticsearch": ComponentType.search,
    "object_storage": ComponentType.object_storage,
    "spark": ComponentType.compute,
}


class LocalDirStateStore:
    """``PlatformStateStore`` for the CLI: state and lock live in the Terraform working directory."""

    def __init__(self, tf_dir: str | Path) -> None:
        self._dir = Path(tf_dir).resolve()

    def state_path(self, key: str) -> str:
        return str(self._dir / STATE_FILE)

    def check_access(self, tenant_id: str) -> bool:
        return True

    def check_lock(self, tenant_id: str) -> bool:
        return True

    def check_encryption(self, tenant_id: str) -> bool:
        return True  # local development state is not encrypted; platform_managed is refused outside dev mode

    def acquire_lock(self, tenant_id: str, key: str) -> str:
        self._dir.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        try:
            fd = os.open(self._dir / LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise LockUnavailableError("state lock is held by another dpe process") from None
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token)
        return token

    def release_lock(self, tenant_id: str, handle: LockHandle) -> None:
        path = self._dir / LOCK_FILE
        if path.is_file() and path.read_text(encoding="utf-8") == handle.token:
            path.unlink()


def cli_render_context(config: dict[str, Any], provider: str) -> RenderContext:
    section = config.get(provider)
    section = section if isinstance(section, dict) else {}
    region = section.get("region") or section.get("location")
    return RenderContext(
        tenant_id=DEFAULT_TENANT_ID,
        project_id=CLI_PROJECT_ID,
        environment_id=CLI_ENVIRONMENT_ID,
        region=region if isinstance(region, str) else None,
    )


def config_to_blueprint(config: dict[str, Any], provider: str) -> SimpleNamespace:
    """Map ``data_platforms`` toggles to Blueprint components, using the adapter's only declared mode."""
    adapter = default_registry().get(provider)
    modes = {c.component: c.modes for c in adapter.capabilities()}
    platforms = config.get("data_platforms")
    platforms = platforms if isinstance(platforms, dict) else {}
    components = []
    for platform, ctype in _COMPONENT_BY_PLATFORM.items():
        if platforms.get(platform, False):
            available = modes.get(ctype) or frozenset({"managed"})
            mode = "managed" if "managed" in available else sorted(available)[0]
            components.append({"type": ctype.value, "mode": mode})
    return SimpleNamespace(components=components)


def render_cli_tfvars(config: dict[str, Any], provider: str) -> dict[str, Any]:
    """Return the Terraform inputs for ``config``.

    Equal to ``dpe.tfvars.build_tfvars`` plus the three ``dpe_*`` tag variables the adapter renders. The adapter
    validates the components first and a failure is reported as a configuration error.
    """
    adapter = default_registry().get(provider)
    blueprint = config_to_blueprint(config, provider)
    errors = [
        {"field": f"data_platforms.{e.component}", "message": e.message}
        for c in blueprint.components
        for e in adapter.validate(ComponentSpec.from_dict(c))
    ]
    if errors:
        raise DPEConfigError("Invalid DPE configuration", errors)
    artifacts = adapter.render(blueprint, cli_render_context(config, provider))
    tfvars = build_tfvars(config, provider)
    tfvars.update({k: v for k, v in artifacts.tfvars.items() if k in artifacts.tags})
    return tfvars


def local_state_backend(tf_dir: str | Path, policy: ModePolicy | None = None) -> StateBackend:
    """The default tenant's ``platform_managed`` backend. Refused unless ``policy`` is in development mode."""
    record = StateBackendRecord(
        id=CLI_ACCOUNT_ID,
        created_at=datetime.now(timezone.utc),
        tenant_id=DEFAULT_TENANT_ID,
        environment_id=CLI_ENVIRONMENT_ID,
        account_id=CLI_ACCOUNT_ID,
        strategy=StateBackendStrategy.platform_managed,
        status=StateBackendStatus.active,
    )
    return PlatformManagedBackend(record, LocalDirStateStore(tf_dir), policy or ModePolicy(dev_mode=True))


def write_backend_file(block: dict[str, Any], tf_dir: str | Path) -> str:
    """Write the ``local`` backend block returned by ``StateBackend.init_config`` and return the file path."""
    if block.get("backend") != "local":
        raise ValueError("the CLI supports only the local development state backend")
    path = Path(tf_dir) / BACKEND_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"terraform": {"backend": {"local": {"path": block["path"]}}}}, indent=2),
                    encoding="utf-8")
    return str(path)
