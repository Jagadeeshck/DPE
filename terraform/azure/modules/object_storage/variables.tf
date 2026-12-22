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

variable "private_endpoint_subnet_id" {
  type = string
}

variable "dns_zone_id" {
  type = string
}

variable "account_name" {
  description = "Globally unique storage account name. Derived from name when null."
  type        = string
  default     = null
}

variable "versioning" {
  type    = bool
  default = true
}

variable "public_access" {
  type    = bool
  default = false
}
