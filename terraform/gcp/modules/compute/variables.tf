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

variable "region" {
  type = string
}

variable "subnetwork_id" {
  description = "Private subnetwork id"
  type        = string
}

variable "master_machine_type" {
  type    = string
  default = "n1-standard-4"
}

variable "worker_machine_type" {
  type    = string
  default = "n1-standard-4"
}

variable "worker_count" {
  type    = number
  default = 2
}
