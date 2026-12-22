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

# Dataproc on the private subnet with internal IPs only.
resource "google_dataproc_cluster" "this" {
  name   = var.name
  region = var.region
  labels = local.labels

  cluster_config {
    gce_cluster_config {
      subnetwork       = var.subnetwork_id
      internal_ip_only = true
    }

    master_config {
      num_instances = 1
      machine_type  = var.master_machine_type
    }

    worker_config {
      num_instances = var.worker_count
      machine_type  = var.worker_machine_type
    }
  }
}
