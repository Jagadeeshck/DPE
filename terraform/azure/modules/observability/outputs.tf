output "private_ips" {
  value = azurerm_network_interface.this[*].private_ip_address
}
