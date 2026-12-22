"""Azure adapter. Terraform lives in ``terraform/azure/modules`` and is composed by ``terraform/azure/blueprint``."""

from __future__ import annotations

from typing import Any, Callable, ClassVar, Mapping

from dpe_providers.base import TerraformAdapter
from dpe_providers.contract import (
    ComponentType as C,
    ConnectionCheck,
    ConnectionRef,
    SecretResolver,
)

# probe(conn, credential) -> Azure subscription id. Injectable so tests and callers need no network.
AzureProbe = Callable[[ConnectionRef, "str | None"], str]


def _default_probe(conn: ConnectionRef, credential: str | None) -> str:
    raise ImportError("no Azure probe configured; inject one that uses federated credentials")


class AzureAdapter(TerraformAdapter):
    provider_id: ClassVar[str] = "azure"
    terraform_dir: ClassVar[str] = "terraform/azure"
    region_var: ClassVar[str] = "azure_location"
    capability_table: ClassVar[Mapping[C, frozenset[str]]] = {
        C.streaming: frozenset({"managed"}),
        C.rdbms: frozenset({"managed"}),
        C.search: frozenset({"self_managed"}),
        C.object_storage: frozenset({"managed"}),
        C.compute: frozenset({"managed"}),
        C.observability: frozenset({"self_managed"}),
    }
    allowed_settings: ClassVar[Mapping[C, frozenset[str]]] = {
        C.streaming: frozenset({"partition_count", "message_retention"}),
        C.rdbms: frozenset(
            {
                "postgres_version",
                "sku_name",
                "storage_mb",
                "username",
                "database_name",
                "key_vault_id",
                "password_secret_ref",
            }
        ),
        C.search: frozenset({"node_count", "vm_size", "disk_size", "admin_ssh_public_key"}),
        C.object_storage: frozenset({"account_name", "versioning"}),
        C.compute: frozenset(),
        C.observability: frozenset({"vm_size", "disk_size", "admin_ssh_public_key"}),
    }

    def __init__(self, probe: AzureProbe | None = None) -> None:
        self._probe = probe or _default_probe

    def _backend_block(self, ctx: Any, key: str) -> dict:
        # RenderContext: state_bucket holds the storage account, state_lock_table the container.
        return {
            "backend": "azurerm",
            "storage_account_name": ctx.state_bucket,
            "container_name": ctx.state_lock_table,
            "key": key,
        }

    def check_connection(self, conn: ConnectionRef, resolver: SecretResolver) -> ConnectionCheck:
        try:
            credential = resolver.resolve(conn.external_id_ref, conn.tenant_id) if conn.external_id_ref else None
            subscription = self._probe(conn, credential)
        except ImportError:
            return ConnectionCheck(False, "no Azure probe is available; cannot check the Azure connection")
        except Exception as exc:  # message only: never echo resolver output or credentials
            return ConnectionCheck(False, f"Azure connection check failed ({type(exc).__name__})")
        if subscription != conn.account_id:
            return ConnectionCheck(False, "connection resolves to a different Azure subscription than the one bound")
        return ConnectionCheck(True, "Azure connection verified", subscription)
