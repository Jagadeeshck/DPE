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
  description = "Used as bucket_prefix when bucket_name is null"
  type        = string
}

variable "bucket_name" {
  type    = string
  default = null
}

variable "versioning" {
  type    = bool
  default = true
}

variable "public_access" {
  description = "Explicit opt-in to relax the S3 public access block"
  type        = bool
  default     = false
}
