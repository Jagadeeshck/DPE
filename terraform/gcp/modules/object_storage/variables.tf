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

variable "location" {
  description = "Bucket location, normally the region"
  type        = string
}

variable "bucket_name" {
  description = "Globally unique bucket name. Defaults to name."
  type        = string
  default     = null
}

variable "versioning" {
  type    = bool
  default = true
}

variable "public_access" {
  description = "Explicit opt-in to allow public access (public access prevention is inherited)"
  type        = bool
  default     = false
}
