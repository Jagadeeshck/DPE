terraform {
  required_version = ">= 1.5"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 5.0"
    }
  }
}

provider "google" {
  project = var.gcp_project
  region  = var.gcp_region
}

# Thin root composed from the Blueprint. DPE renders its variables with GcpAdapter.render.
# Every labelable resource gets dpe_tenant, dpe_project and dpe_environment inside the modules.
locals {
  prefix = "dpe-${substr(sha1("${var.dpe_tenant}/${var.dpe_project}/${var.dpe_environment}"), 0, 10)}"
  zone   = coalesce(var.gcp_zone, "${var.gcp_region}-a")
}

module "network" {
  source = "../modules/network"

  dpe_tenant      = var.dpe_tenant
  dpe_project     = var.dpe_project
  dpe_environment = var.dpe_environment
  name            = local.prefix
  cidr            = var.network_cidr
}

module "streaming" {
  source = "../modules/streaming"
  count  = var.enable_streaming ? 1 : 0

  dpe_tenant                 = var.dpe_tenant
  dpe_project                = var.dpe_project
  dpe_environment            = var.dpe_environment
  name                       = coalesce(var.streaming_name, "${local.prefix}-streaming")
  message_retention_duration = var.streaming_message_retention_duration
}

module "rdbms" {
  source = "../modules/rdbms"
  count  = var.enable_rdbms ? 1 : 0

  dpe_tenant                  = var.dpe_tenant
  dpe_project                 = var.dpe_project
  dpe_environment             = var.dpe_environment
  name                        = coalesce(var.rdbms_name, "${local.prefix}-rdbms")
  network_id                  = module.network.network_id
  private_services_connection = module.network.private_services_connection
  database_version            = var.rdbms_database_version
  tier                        = var.rdbms_tier
  username                    = var.rdbms_username
  database_name               = var.rdbms_database_name
  password_secret_ref         = var.rdbms_password_secret_ref
  public_access               = var.rdbms_public_access
}

module "search" {
  source = "../modules/search"
  count  = var.enable_search ? 1 : 0

  dpe_tenant      = var.dpe_tenant
  dpe_project     = var.dpe_project
  dpe_environment = var.dpe_environment
  name            = coalesce(var.search_name, "${local.prefix}-search")
  zone            = local.zone
  subnetwork_id   = module.network.subnetwork_id
  node_count      = var.search_node_count
  machine_type    = var.search_machine_type
  disk_size       = var.search_disk_size
  public_access   = var.search_public_access
}

module "object_storage" {
  source = "../modules/object_storage"
  count  = var.enable_object_storage ? 1 : 0

  dpe_tenant      = var.dpe_tenant
  dpe_project     = var.dpe_project
  dpe_environment = var.dpe_environment
  name            = coalesce(var.object_storage_name, "${local.prefix}-object-storage")
  location        = var.gcp_region
  bucket_name     = var.object_storage_bucket_name
  versioning      = var.object_storage_versioning
  public_access   = var.object_storage_public_access
}

module "compute" {
  source = "../modules/compute"
  count  = var.enable_compute ? 1 : 0

  dpe_tenant          = var.dpe_tenant
  dpe_project         = var.dpe_project
  dpe_environment     = var.dpe_environment
  name                = coalesce(var.compute_name, "${local.prefix}-compute")
  region              = var.gcp_region
  subnetwork_id       = module.network.subnetwork_id
  master_machine_type = var.compute_master_machine_type
  worker_machine_type = var.compute_worker_machine_type
  worker_count        = var.compute_worker_count
}

module "observability" {
  source = "../modules/observability"
  count  = var.enable_observability ? 1 : 0

  dpe_tenant      = var.dpe_tenant
  dpe_project     = var.dpe_project
  dpe_environment = var.dpe_environment
  name            = coalesce(var.observability_name, "${local.prefix}-observability")
  zone            = local.zone
  subnetwork_id   = module.network.subnetwork_id
  machine_type    = var.observability_machine_type
  disk_size       = var.observability_disk_size
  public_access   = var.observability_public_access
}
