terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

# Thin root composed from the Blueprint. DPE renders its variables with AwsAdapter.render.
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
  cidr            = var.network_cidr
}

module "streaming" {
  source = "../modules/streaming"
  count  = var.enable_streaming ? 1 : 0

  dpe_tenant         = var.dpe_tenant
  dpe_project        = var.dpe_project
  dpe_environment    = var.dpe_environment
  name               = coalesce(var.streaming_name, "${local.prefix}-streaming")
  subnet_ids         = module.network.subnet_ids
  security_group_ids = [module.network.security_group_id]
  kafka_version      = var.streaming_kafka_version
  broker_nodes       = var.streaming_broker_nodes
  instance_type      = var.streaming_instance_type
  public_access      = var.streaming_public_access
}

module "rdbms" {
  source = "../modules/rdbms"
  count  = var.enable_rdbms ? 1 : 0

  dpe_tenant          = var.dpe_tenant
  dpe_project         = var.dpe_project
  dpe_environment     = var.dpe_environment
  name                = coalesce(var.rdbms_name, "${local.prefix}-rdbms")
  subnet_ids          = module.network.subnet_ids
  security_group_ids  = [module.network.security_group_id]
  engine              = var.rdbms_engine
  instance_class      = var.rdbms_instance_class
  allocated_storage   = var.rdbms_allocated_storage
  username            = var.rdbms_username
  password_secret_ref = var.rdbms_password_secret_ref
  public_access       = var.rdbms_public_access
}

module "search" {
  source = "../modules/search"
  count  = var.enable_search ? 1 : 0

  dpe_tenant         = var.dpe_tenant
  dpe_project        = var.dpe_project
  dpe_environment    = var.dpe_environment
  name               = coalesce(var.search_name, "${local.prefix}-search")
  subnet_ids         = module.network.subnet_ids
  security_group_ids = [module.network.security_group_id]
  node_count         = var.search_node_count
  instance_type      = var.search_instance_type
  volume_size        = var.search_volume_size
  public_access      = var.search_public_access
}

module "object_storage" {
  source = "../modules/object_storage"
  count  = var.enable_object_storage ? 1 : 0

  dpe_tenant      = var.dpe_tenant
  dpe_project     = var.dpe_project
  dpe_environment = var.dpe_environment
  name            = coalesce(var.object_storage_name, "${local.prefix}-object-storage")
  bucket_name     = var.object_storage_bucket_name
  versioning      = var.object_storage_versioning
  public_access   = var.object_storage_public_access
}

module "compute" {
  source = "../modules/compute"
  count  = var.enable_compute ? 1 : 0

  dpe_tenant         = var.dpe_tenant
  dpe_project        = var.dpe_project
  dpe_environment    = var.dpe_environment
  name               = coalesce(var.compute_name, "${local.prefix}-compute")
  subnet_ids         = module.network.subnet_ids
  security_group_ids = [module.network.security_group_id]
  release_label      = var.compute_release_label
}

module "observability" {
  source = "../modules/observability"
  count  = var.enable_observability ? 1 : 0

  dpe_tenant         = var.dpe_tenant
  dpe_project        = var.dpe_project
  dpe_environment    = var.dpe_environment
  name               = coalesce(var.observability_name, "${local.prefix}-observability")
  subnet_ids         = module.network.subnet_ids
  security_group_ids = [module.network.security_group_id]
  instance_type      = var.observability_instance_type
  volume_size        = var.observability_volume_size
  public_access      = var.observability_public_access
}
