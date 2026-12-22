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

# Self-managed search VMs on the private subnet. Install the software with the repo Ansible roles.
resource "google_compute_instance" "this" {
  count        = var.node_count
  name         = "${var.name}-${count.index}"
  machine_type = var.machine_type
  zone         = var.zone
  labels       = local.labels

  boot_disk {
    initialize_params {
      image = "ubuntu-os-cloud/ubuntu-2204-lts"
      size  = var.disk_size
    }
  }

  network_interface {
    subnetwork = var.subnetwork_id

    # No external address unless public_access is set explicitly.
    dynamic "access_config" {
      for_each = var.public_access ? [1] : []
      content {}
    }
  }

  shielded_instance_config {
    enable_secure_boot = true
  }
}
