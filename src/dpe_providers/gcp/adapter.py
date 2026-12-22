"""GCP adapter. Terraform lives in ``terraform/gcp/modules`` and is composed by ``terraform/gcp/blueprint``."""

from __future__ import annotations

import re
from typing import Any, Callable, ClassVar, Mapping

from dpe_providers.base import TerraformAdapter
from dpe_providers.contract import (
    ComponentType as C,
    ConnectionCheck,
    ConnectionRef,
    SecretResolver,
)

# probe(conn, credential) -> GCP project id. Injectable so tests and callers need no network.
GcpProbe = Callable[[ConnectionRef, "str | None"], str]

_LABEL_MAX = 63
_INVALID_LABEL_CHARS = re.compile(r"[^a-z0-9_-]")


def sanitize_label(value: str) -> str:
    """Return ``value`` as a GCP label value: lowercase ``[a-z0-9_-]``, at most 63 characters."""
    return _INVALID_LABEL_CHARS.sub("_", value.lower())[:_LABEL_MAX]


def _default_probe(conn: ConnectionRef, credential: str | None) -> str:
    raise ImportError("no GCP probe configured; inject one that uses federated credentials")


class GcpAdapter(TerraformAdapter):
    provider_id: ClassVar[str] = "gcp"
    terraform_dir: ClassVar[str] = "terraform/gcp"
    region_var: ClassVar[str] = "gcp_region"

    capability_table: ClassVar[Mapping[C, frozenset[str]]] = {
        C.streaming: frozenset({"managed"}),
        C.rdbms: frozenset({"managed"}),
        C.search: frozenset({"self_managed"}),
        C.object_storage: frozenset({"managed"}),
        C.compute: frozenset({"managed"}),
        C.observability: frozenset({"self_managed"}),
    }
    allowed_settings: ClassVar[Mapping[C, frozenset[str]]] = {
        C.streaming: frozenset({"message_retention_duration"}),
        C.rdbms: frozenset({"database_version", "tier", "username", "database_name", "password_secret_ref"}),
        C.search: frozenset({"node_count", "machine_type", "disk_size"}),
        C.object_storage: frozenset({"bucket_name", "versioning"}),
        C.compute: frozenset({"master_machine_type", "worker_machine_type", "worker_count"}),
        C.observability: frozenset({"machine_type", "disk_size"}),
    }

    def __init__(self, probe: GcpProbe | None = None) -> None:
        self._probe = probe or _default_probe

    def format_tags(self, tags: dict[str, str]) -> dict[str, str]:
        return {key: sanitize_label(value) for key, value in tags.items()}

    def _backend_block(self, ctx: Any, key: str) -> dict:
        return {"backend": "gcs", "bucket": ctx.state_bucket, "prefix": key}

    def check_connection(self, conn: ConnectionRef, resolver: SecretResolver) -> ConnectionCheck:
        try:
            credential = resolver.resolve(conn.external_id_ref, conn.tenant_id) if conn.external_id_ref else None
            project = self._probe(conn, credential)
        except ImportError:
            return ConnectionCheck(False, "no GCP probe is available; cannot check the GCP connection")
        except Exception as exc:  # message only: never echo resolver output or credentials
            return ConnectionCheck(False, f"GCP connection check failed ({type(exc).__name__})")
        if project != conn.account_id:
            return ConnectionCheck(False, "connection resolves to a different GCP project than the one bound")
        return ConnectionCheck(True, "GCP connection verified", project)
