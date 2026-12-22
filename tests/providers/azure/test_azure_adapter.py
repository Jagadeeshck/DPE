from __future__ import annotations

import re
from pathlib import Path

from dpe_providers.aws import AwsAdapter
from dpe_providers.azure import AzureAdapter
from dpe_providers.contract import ConnectionRef, RenderContext
from dpe_providers.gcp import GcpAdapter

BLUEPRINT = Path(__file__).resolve().parents[3] / "terraform" / "azure" / "blueprint"
MODULES = BLUEPRINT.parent / "modules"


class _Resolver:
    def resolve(self, ref, tenant_id):
        return "cred"


def test_capabilities_match_aws_and_gcp():
    azure = AzureAdapter().capabilities()
    assert azure == AwsAdapter().capabilities()
    assert azure == GcpAdapter().capabilities()


def test_backend_config_azurerm():
    cfg = AzureAdapter().backend_config(
        RenderContext("t", "p", "e", "westeurope", state_bucket="sa", state_lock_table="c")
    )
    assert cfg == {
        "backend": "azurerm",
        "storage_account_name": "sa",
        "container_name": "c",
        "key": "tenants/t/projects/p/envs/e",
    }


def test_blueprint_composes_network_modules():
    text = (BLUEPRINT / "main.tf").read_text()
    for module in ("network", "streaming", "rdbms", "search", "object_storage", "compute", "observability"):
        assert re.search(rf'module "{module}"', text)
        assert (MODULES / module / "main.tf").is_file()


def test_network_declares_vnet_nsg_and_private_endpoints():
    network = (MODULES / "network" / "main.tf").read_text()
    assert 'resource "azurerm_virtual_network"' in network
    assert 'resource "azurerm_network_security_group"' in network
    assert 'access                     = "Deny"' in network
    assert 'resource "azurerm_private_dns_zone"' in network
    for module in ("streaming", "object_storage", "compute"):
        assert 'resource "azurerm_private_endpoint"' in (MODULES / module / "main.tf").read_text()


def test_check_connection_probe():
    conn = ConnectionRef("azure", "t", "sub-1", role="app-1")
    assert AzureAdapter(probe=lambda c, x: "sub-1").check_connection(conn, _Resolver()).ok
    assert not AzureAdapter(probe=lambda c, x: "other").check_connection(conn, _Resolver()).ok
    assert not AzureAdapter().check_connection(conn, _Resolver()).ok
