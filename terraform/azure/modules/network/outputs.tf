output "resource_group_name" {
  value = azurerm_resource_group.this.name
}

output "location" {
  value = azurerm_resource_group.this.location
}

output "virtual_network_id" {
  value = azurerm_virtual_network.this.id
}

output "virtual_network_name" {
  value = azurerm_virtual_network.this.name
}

output "workload_subnet_id" {
  value = azurerm_subnet.workload.id
}

output "private_endpoint_subnet_id" {
  value = azurerm_subnet.private_endpoints.id
}

output "database_subnet_id" {
  value = azurerm_subnet.database.id
}

output "databricks_host_subnet_name" {
  value = azurerm_subnet.databricks_host.name
}

output "databricks_container_subnet_name" {
  value = azurerm_subnet.databricks_container.name
}

output "databricks_host_nsg_association_id" {
  value = azurerm_subnet_network_security_group_association.databricks_host.id
}

output "databricks_container_nsg_association_id" {
  value = azurerm_subnet_network_security_group_association.databricks_container.id
}

output "blob_dns_zone_id" {
  value      = azurerm_private_dns_zone.blob.id
  depends_on = [azurerm_private_dns_zone_virtual_network_link.blob]
}

output "servicebus_dns_zone_id" {
  value      = azurerm_private_dns_zone.servicebus.id
  depends_on = [azurerm_private_dns_zone_virtual_network_link.servicebus]
}

output "postgres_dns_zone_id" {
  value      = azurerm_private_dns_zone.postgres.id
  depends_on = [azurerm_private_dns_zone_virtual_network_link.postgres]
}

output "databricks_dns_zone_id" {
  value      = azurerm_private_dns_zone.databricks.id
  depends_on = [azurerm_private_dns_zone_virtual_network_link.databricks]
}
