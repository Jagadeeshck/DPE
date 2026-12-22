output "network_id" {
  value = google_compute_network.this.id
}

output "subnetwork_id" {
  value = google_compute_subnetwork.private.id
}

output "private_services_connection" {
  description = "Private Service Access connection id. Managed services depend on it."
  value       = google_service_networking_connection.private_services.id
}
