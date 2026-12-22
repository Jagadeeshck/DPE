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

# The password comes from Secret Manager. Only the secret name is a variable, never the value.
data "google_secret_manager_secret_version" "password" {
  count  = var.password_secret_ref == null ? 0 : 1
  secret = var.password_secret_ref
}

resource "google_sql_database_instance" "this" {
  name                = var.name
  database_version    = var.database_version
  deletion_protection = var.deletion_protection

  settings {
    tier        = var.tier
    user_labels = local.labels

    backup_configuration {
      enabled = true
    }

    ip_configuration {
      ipv4_enabled    = var.public_access
      private_network = var.network_id
    }
  }

  depends_on = [var.private_services_connection]
}

resource "google_sql_user" "admin" {
  name     = var.username
  instance = google_sql_database_instance.this.name
  password = data.google_secret_manager_secret_version.password[0].secret_data

  lifecycle {
    precondition {
      condition     = var.password_secret_ref != null
      error_message = "password_secret_ref must name a Secret Manager secret holding the admin password."
    }
  }
}

resource "google_sql_database" "this" {
  name     = var.database_name
  instance = google_sql_database_instance.this.name
}
