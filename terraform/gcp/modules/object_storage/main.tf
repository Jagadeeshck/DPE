terraform {
  required_version = ">= 1.5"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 5.0"
    }
  }
}

locals {
  labels = {
    dpe_tenant      = var.dpe_tenant
    dpe_project     = var.dpe_project
    dpe_environment = var.dpe_environment
  }
}

resource "google_storage_bucket" "this" {
  name                        = coalesce(var.bucket_name, var.name)
  location                    = var.location
  uniform_bucket_level_access = true
  public_access_prevention    = var.public_access ? "inherited" : "enforced"
  labels                      = local.labels

  versioning {
    enabled = var.versioning
  }
}
