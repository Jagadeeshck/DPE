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

variable "cidr" {
  description = "Private subnet CIDR block"
  type        = string
  default     = "10.10.0.0/20"
}
