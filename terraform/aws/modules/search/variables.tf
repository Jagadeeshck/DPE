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

variable "instance_type" {
  type    = string
  default = "t3.large"
}

variable "volume_size" {
  type    = number
  default = 50
}

variable "node_count" {
  type    = number
  default = 1
}

variable "public_access" {
  description = "Explicit opt-in to a public IP address"
  type        = bool
  default     = false
}
