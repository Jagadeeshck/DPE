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

variable "aws_region" {
  type    = string
  default = null
}

variable "bucket_name" {
  description = "Name of the state bucket"
  type        = string
}

variable "lock_table_name" {
  type    = string
  default = "dpe-terraform-locks"
}
