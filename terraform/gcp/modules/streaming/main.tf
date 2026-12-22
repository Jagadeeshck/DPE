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

resource "google_pubsub_topic" "this" {
  name                       = var.name
  labels                     = local.labels
  message_retention_duration = var.message_retention_duration
}
