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
  default = null
}

variable "bucket_name" {
  description = "Name of the state bucket"
  type        = string
}
