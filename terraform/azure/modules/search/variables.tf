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

variable "location" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "subnet_id" {
  type = string
}

variable "admin_ssh_public_key" {
  description = "SSH public key (not a secret) for the admin user"
  type        = string
}

variable "node_count" {
  type    = number
  default = 1
}

variable "vm_size" {
  type    = string
  default = "Standard_D4s_v5"
}

variable "disk_size" {
  type    = number
  default = 50
}

variable "public_access" {
  description = "Accepted for contract parity. VMs never get a public IP."
  type        = bool
  default     = false
}
