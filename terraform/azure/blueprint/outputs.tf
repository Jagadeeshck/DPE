output "resource_group_name" {
  value = module.network.resource_group_name
}

output "virtual_network_id" {
  value = module.network.virtual_network_id
}

output "streaming_namespace_id" {
  value = one(module.streaming[*].namespace_id)
}

output "rdbms_fqdn" {
  value = one(module.rdbms[*].fqdn)
}

output "object_storage_account" {
  value = one(module.object_storage[*].storage_account_name)
}

output "compute_workspace_url" {
  value = one(module.compute[*].workspace_url)
}

output "search_private_ips" {
  value = one(module.search[*].private_ips)
}

output "observability_private_ips" {
  value = one(module.observability[*].private_ips)
}
