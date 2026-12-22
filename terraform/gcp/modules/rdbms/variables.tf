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

variable "name" {
  type = string
}

variable "network_id" {
  description = "VPC network id used for the private IP"
  type        = string
}

variable "private_services_connection" {
  description = "Private Service Access connection id from the network module"
  type        = string
  default     = null
}

variable "database_version" {
  type    = string
  default = "POSTGRES_14"
}

variable "tier" {
  type    = string
  default = "db-custom-2-7680"
}

variable "username" {
  type    = string
  default = "dpe_admin"
}

variable "database_name" {
  type    = string
  default = "dpe"
}

variable "password_secret_ref" {
  description = "Name of a Secret Manager secret holding the admin password"
  type        = string
  default     = null
}

variable "deletion_protection" {
  type    = bool
  default = true
}

variable "public_access" {
  description = "Explicit opt-in to a public IPv4 address"
  type        = bool
  default     = false
}
