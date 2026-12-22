output "network_id" {
  value = module.network.network_id
}

output "streaming_topic_id" {
  value = one(module.streaming[*].topic_id)
}

output "rdbms_connection_name" {
  value = one(module.rdbms[*].connection_name)
}

output "object_storage_bucket" {
  value = one(module.object_storage[*].bucket_name)
}

output "compute_cluster_id" {
  value = one(module.compute[*].cluster_id)
}

output "search_private_ips" {
  value = one(module.search[*].private_ips)
}

output "observability_private_ips" {
  value = one(module.observability[*].private_ips)
}
