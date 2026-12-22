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

variable "message_retention_duration" {
  description = "How long the topic retains published messages, in seconds with an s suffix"
  type        = string
  default     = "86400s"
}
