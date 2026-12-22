variable "dpe_tenant" {
  description = "Applied as the dpe_tenant tag"
  type        = string
}

variable "dpe_project" {
  description = "Applied as the dpe_project tag"
  type        = string
}

variable "dpe_environment" {
  description = "Applied as the dpe_environment tag"
  type        = string
}

variable "azure_subscription_id" {
  type    = string
  default = null
}

variable "azure_location" {
  type    = string
  default = "westeurope"
}

variable "network_cidr" {
  type    = string
  default = "10.20.0.0/20"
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

variable "streaming_partition_count" {
  type    = number
  default = 2
}

variable "streaming_message_retention" {
  type    = number
  default = 1
}

variable "rdbms_key_vault_id" {
  type    = string
  default = null
}

variable "rdbms_password_secret_ref" {
  type    = string
  default = null
}

variable "rdbms_postgres_version" {
  type    = string
  default = "14"
}

variable "rdbms_sku_name" {
  type    = string
  default = "GP_Standard_D2s_v3"
}

variable "rdbms_storage_mb" {
  type    = number
  default = 32768
}

variable "rdbms_username" {
  type    = string
  default = "dpe_admin"
}

variable "rdbms_database_name" {
  type    = string
  default = "dpe"
}

variable "search_admin_ssh_public_key" {
  type    = string
  default = null
}

variable "search_node_count" {
  type    = number
  default = 1
}

variable "search_vm_size" {
  type    = string
  default = "Standard_D4s_v5"
}

variable "search_disk_size" {
  type    = number
  default = 50
}

variable "object_storage_account_name" {
  type    = string
  default = null
}

variable "object_storage_versioning" {
  type    = bool
  default = true
}

variable "observability_admin_ssh_public_key" {
  type    = string
  default = null
}

variable "observability_vm_size" {
  type    = string
  default = "Standard_D2s_v5"
}

variable "observability_disk_size" {
  type    = number
  default = 50
}
