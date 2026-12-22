variable "dpe_tenant" {
  description = "Tenant id, applied as the dpe_tenant tag"
  type        = string
}

variable "dpe_project" {
  description = "Project id, applied as the dpe_project tag"
  type        = string
}

variable "dpe_environment" {
  description = "Environment id, applied as the dpe_environment tag"
  type        = string
}

variable "name" {
  type = string
}

variable "location" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "database_subnet_id" {
  type = string
}

variable "private_dns_zone_id" {
  type = string
}

variable "key_vault_id" {
  description = "Resource id of the Key Vault holding the password secret"
  type        = string
}

variable "password_secret_ref" {
  description = "Name of the Key Vault secret with the administrator password"
  type        = string
}

variable "postgres_version" {
  type    = string
  default = "14"
}

variable "sku_name" {
  type    = string
  default = "GP_Standard_D2s_v3"
}

variable "storage_mb" {
  type    = number
  default = 32768
}

variable "username" {
  type    = string
  default = "dpe_admin"
}

variable "database_name" {
  type    = string
  default = "dpe"
}
