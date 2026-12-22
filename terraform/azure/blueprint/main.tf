terraform {
  required_version = ">= 1.5"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = ">= 3.100, < 5.0"
    }
  }
}

provider "azurerm" {
  features {}
  subscription_id = var.azure_subscription_id
}

# Thin root composed from the Blueprint. DPE renders its variables with AzureAdapter.render.
# Every taggable resource gets dpe_tenant, dpe_project and dpe_environment inside the modules.
locals {
  prefix = "dpe-${substr(sha1("${var.dpe_tenant}/${var.dpe_project}/${var.dpe_environment}"), 0, 10)}"
}

module "network" {
  source = "../modules/network"

  dpe_tenant      = var.dpe_tenant
  dpe_project     = var.dpe_project
  dpe_environment = var.dpe_environment
  name            = local.prefix
  location        = var.azure_location
  cidr            = var.network_cidr
}

module "streaming" {
  source = "../modules/streaming"
  count  = var.enable_streaming ? 1 : 0

  dpe_tenant                 = var.dpe_tenant
  dpe_project                = var.dpe_project
  dpe_environment            = var.dpe_environment
  name                       = coalesce(var.streaming_name, "${local.prefix}-streaming")
  location                   = module.network.location
  resource_group_name        = module.network.resource_group_name
  private_endpoint_subnet_id = module.network.private_endpoint_subnet_id
  dns_zone_id                = module.network.servicebus_dns_zone_id
  partition_count            = var.streaming_partition_count
  message_retention          = var.streaming_message_retention
  public_access              = var.streaming_public_access
}

module "rdbms" {
  source = "../modules/rdbms"
  count  = var.enable_rdbms ? 1 : 0

  dpe_tenant          = var.dpe_tenant
  dpe_project         = var.dpe_project
  dpe_environment     = var.dpe_environment
  name                = coalesce(var.rdbms_name, "${local.prefix}-rdbms")
  location            = module.network.location
  resource_group_name = module.network.resource_group_name
  database_subnet_id  = module.network.database_subnet_id
  private_dns_zone_id = module.network.postgres_dns_zone_id
  key_vault_id        = var.rdbms_key_vault_id
  password_secret_ref = var.rdbms_password_secret_ref
  postgres_version    = var.rdbms_postgres_version
  sku_name            = var.rdbms_sku_name
  storage_mb          = var.rdbms_storage_mb
  username            = var.rdbms_username
  database_name       = var.rdbms_database_name
}

module "search" {
  source = "../modules/search"
  count  = var.enable_search ? 1 : 0

  dpe_tenant           = var.dpe_tenant
  dpe_project          = var.dpe_project
  dpe_environment      = var.dpe_environment
  name                 = coalesce(var.search_name, "${local.prefix}-search")
  location             = module.network.location
  resource_group_name  = module.network.resource_group_name
  subnet_id            = module.network.workload_subnet_id
  admin_ssh_public_key = var.search_admin_ssh_public_key
  node_count           = var.search_node_count
  vm_size              = var.search_vm_size
  disk_size            = var.search_disk_size
  public_access        = var.search_public_access
}

module "object_storage" {
  source = "../modules/object_storage"
  count  = var.enable_object_storage ? 1 : 0

  dpe_tenant                 = var.dpe_tenant
  dpe_project                = var.dpe_project
  dpe_environment            = var.dpe_environment
  name                       = coalesce(var.object_storage_name, "${local.prefix}-object-storage")
  location                   = module.network.location
  resource_group_name        = module.network.resource_group_name
  private_endpoint_subnet_id = module.network.private_endpoint_subnet_id
  dns_zone_id                = module.network.blob_dns_zone_id
  account_name               = var.object_storage_account_name
  versioning                 = var.object_storage_versioning
  public_access              = var.object_storage_public_access
}

module "compute" {
  source = "../modules/compute"
  count  = var.enable_compute ? 1 : 0

  dpe_tenant                   = var.dpe_tenant
  dpe_project                  = var.dpe_project
  dpe_environment              = var.dpe_environment
  name                         = coalesce(var.compute_name, "${local.prefix}-compute")
  location                     = module.network.location
  resource_group_name          = module.network.resource_group_name
  virtual_network_id           = module.network.virtual_network_id
  host_subnet_name             = module.network.databricks_host_subnet_name
  container_subnet_name        = module.network.databricks_container_subnet_name
  host_nsg_association_id      = module.network.databricks_host_nsg_association_id
  container_nsg_association_id = module.network.databricks_container_nsg_association_id
  private_endpoint_subnet_id   = module.network.private_endpoint_subnet_id
  dns_zone_id                  = module.network.databricks_dns_zone_id
}

module "observability" {
  source = "../modules/observability"
  count  = var.enable_observability ? 1 : 0

  dpe_tenant           = var.dpe_tenant
  dpe_project          = var.dpe_project
  dpe_environment      = var.dpe_environment
  name                 = coalesce(var.observability_name, "${local.prefix}-observability")
  location             = module.network.location
  resource_group_name  = module.network.resource_group_name
  subnet_id            = module.network.workload_subnet_id
  admin_ssh_public_key = var.observability_admin_ssh_public_key
  vm_size              = var.observability_vm_size
  disk_size            = var.observability_disk_size
  public_access        = var.observability_public_access
}
