variable "dpe_tenant" {
  description = "Tenant id, applied as the dpe_tenant label"
  type        = string
}

variable "dpe_project" {
  description = "Project id, applied as the dpe_project label"
  type        = string
}

variable "dpe_environment" {
  description = "Environment id, applied as the dpe_environment label"
  type        = string
}

variable "gcp_project" {
  type    = string
  default = null
}

variable "gcp_region" {
  type    = string
  default = "us-central1"
}

variable "gcp_zone" {
  type    = string
  default = null
}

variable "network_cidr" {
  type    = string
  default = "10.10.0.0/20"
}

variable "enable_streaming" {
  type    = bool
  default = false
}

variable "streaming_mode" {
  type    = string
  default = "managed"
}

variable "streaming_name" {
  type    = string
  default = null
}

variable "streaming_public_access" {
  type    = bool
  default = false
}

variable "enable_rdbms" {
  type    = bool
  default = false
}

variable "rdbms_mode" {
  type    = string
  default = "managed"
}

variable "rdbms_name" {
  type    = string
  default = null
}

variable "rdbms_public_access" {
  type    = bool
  default = false
}

variable "enable_search" {
  type    = bool
  default = false
}

variable "search_mode" {
  type    = string
  default = "self_managed"
}

variable "search_name" {
  type    = string
  default = null
}

variable "search_public_access" {
  type    = bool
  default = false
}

variable "enable_object_storage" {
  type    = bool
  default = false
}

variable "object_storage_mode" {
  type    = string
  default = "managed"
}

variable "object_storage_name" {
  type    = string
  default = null
}

variable "object_storage_public_access" {
  type    = bool
  default = false
}

variable "enable_compute" {
  type    = bool
  default = false
}

variable "compute_mode" {
  type    = string
  default = "managed"
}

variable "compute_name" {
  type    = string
  default = null
}

variable "enable_observability" {
  type    = bool
  default = false
}

variable "observability_mode" {
  type    = string
  default = "self_managed"
}

variable "observability_name" {
  type    = string
  default = null
}

variable "observability_public_access" {
  type    = bool
  default = false
}

variable "streaming_message_retention_duration" {
  type    = string
  default = "86400s"
}

variable "rdbms_database_version" {
  type    = string
  default = "POSTGRES_14"
}

variable "rdbms_tier" {
  type    = string
  default = "db-custom-2-7680"
}

variable "rdbms_username" {
  type    = string
  default = "dpe_admin"
}

variable "rdbms_database_name" {
  type    = string
  default = "dpe"
}

variable "rdbms_password_secret_ref" {
  type    = string
  default = null
}

variable "search_node_count" {
  type    = number
  default = 1
}

variable "search_machine_type" {
  type    = string
  default = "e2-standard-4"
}

variable "search_disk_size" {
  type    = number
  default = 50
}

variable "object_storage_bucket_name" {
  type    = string
  default = null
}

variable "object_storage_versioning" {
  type    = bool
  default = true
}

variable "compute_master_machine_type" {
  type    = string
  default = "n1-standard-4"
}

variable "compute_worker_machine_type" {
  type    = string
  default = "n1-standard-4"
}

variable "compute_worker_count" {
  type    = number
  default = 2
}

variable "observability_machine_type" {
  type    = string
  default = "e2-standard-2"
}

variable "observability_disk_size" {
  type    = number
  default = 50
}
