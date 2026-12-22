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

variable "kafka_version" {
  type    = string
  default = "3.5.1"
}

variable "broker_nodes" {
  description = "Must be a multiple of the number of subnets"
  type        = number
  default     = 2
}

variable "instance_type" {
  type    = string
  default = "kafka.t3.small"
}

variable "public_access" {
  description = "Explicit opt-in to public broker endpoints"
  type        = bool
  default     = false
}
