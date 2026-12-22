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

variable "subnet_ids" {
  description = "Private subnet ids"
  type        = list(string)
}

variable "security_group_ids" {
  description = "Security groups attached to the component"
  type        = list(string)
}

variable "engine" {
  type    = string
  default = "postgres"
}

variable "instance_class" {
  type    = string
  default = "db.t3.medium"
}

variable "allocated_storage" {
  type    = number
  default = 20
}

variable "username" {
  type    = string
  default = "dpe_admin"
}

variable "password_secret_ref" {
  description = "Name of a Secrets Manager secret holding the master password. Null lets RDS manage the password."
  type        = string
  default     = null
}

variable "public_access" {
  description = "Explicit opt-in to a publicly accessible instance"
  type        = bool
  default     = false
}
