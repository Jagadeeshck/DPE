output "vpc_id" {
  value = module.network.vpc_id
}

output "streaming_cluster_arn" {
  value = one(module.streaming[*].cluster_arn)
}

output "rdbms_endpoint" {
  value = one(module.rdbms[*].endpoint)
}

output "object_storage_bucket" {
  value = one(module.object_storage[*].bucket_name)
}

output "compute_application_arn" {
  value = one(module.compute[*].application_arn)
}

output "search_private_ips" {
  value = one(module.search[*].private_ips)
}

output "observability_private_ips" {
  value = one(module.observability[*].private_ips)
}
