output "private_ips" {
  value = google_compute_instance.this[*].network_interface[0].network_ip
}
