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
  default = "us-east-1"
}

variable "network_cidr" {
  type    = string
  default = "10.0.0.0/16"
}

variable "enable_streaming" {
  type    = bool
  default = false
}

variable "streaming_mode" {
  type    = string
  default = "managed"
}

variable "streaming_name" {
  type    = string
  default = null
}

variable "enable_rdbms" {
  type    = bool
  default = false
}

variable "rdbms_mode" {
  type    = string
  default = "managed"
}

variable "rdbms_name" {
  type    = string
  default = null
}

variable "enable_search" {
  type    = bool
  default = false
}

variable "search_mode" {
  type    = string
  default = "self_managed"
}

variable "search_name" {
  type    = string
  default = null
}

variable "enable_object_storage" {
  type    = bool
  default = false
}

variable "object_storage_mode" {
  type    = string
  default = "managed"
}

variable "object_storage_name" {
  type    = string
  default = null
}

variable "enable_compute" {
  type    = bool
  default = false
}

variable "compute_mode" {
  type    = string
  default = "managed"
}

variable "compute_name" {
  type    = string
  default = null
}

variable "enable_observability" {
  type    = bool
  default = false
}

variable "observability_mode" {
  type    = string
  default = "self_managed"
}

variable "observability_name" {
  type    = string
  default = null
}

variable "streaming_public_access" {
  type    = bool
  default = false
}

variable "rdbms_public_access" {
  type    = bool
  default = false
}

variable "search_public_access" {
  type    = bool
  default = false
}

variable "object_storage_public_access" {
  type    = bool
  default = false
}

variable "observability_public_access" {
  type    = bool
  default = false
}

variable "streaming_broker_nodes" {
  type    = number
  default = 2
}

variable "streaming_instance_type" {
  type    = string
  default = "kafka.t3.small"
}

variable "streaming_kafka_version" {
  type    = string
  default = "3.5.1"
}

variable "rdbms_engine" {
  type    = string
  default = "postgres"
}

variable "rdbms_instance_class" {
  type    = string
  default = "db.t3.medium"
}

variable "rdbms_allocated_storage" {
  type    = number
  default = 20
}

variable "rdbms_username" {
  type    = string
  default = "dpe_admin"
}

variable "rdbms_password_secret_ref" {
  type    = string
  default = null
}

variable "search_node_count" {
  type    = number
  default = 1
}

variable "search_instance_type" {
  type    = string
  default = "t3.large"
}

variable "search_volume_size" {
  type    = number
  default = 50
}

variable "object_storage_bucket_name" {
  type    = string
  default = null
}

variable "object_storage_versioning" {
  type    = bool
  default = true
}

variable "compute_release_label" {
  type    = string
  default = "emr-6.15.0"
}

variable "observability_instance_type" {
  type    = string
  default = "t3.large"
}

variable "observability_volume_size" {
  type    = number
  default = 50
}
