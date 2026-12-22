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

variable "zone" {
  type = string
}

variable "subnetwork_id" {
  description = "Private subnetwork id"
  type        = string
}

variable "node_count" {
  type    = number
  default = 1
}

variable "machine_type" {
  type    = string
  default = "e2-standard-4"
}

variable "disk_size" {
  description = "Boot disk size in GB"
  type        = number
  default     = 50
}

variable "public_access" {
  description = "Explicit opt-in to an external address"
  type        = bool
  default     = false
}
