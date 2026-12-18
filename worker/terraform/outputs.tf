output "app_name" {
  value = juju_application.loki_worker.name
}

output "units" {
  value       = juju_application.loki_worker.units
  description = "Number of units deployed for the application"
}

output "provides" {
  value       = {}
  description = "All Juju integration endpoints where the charm is the provider"
}

output "requires" {
  value = {
    loki_cluster = "loki-cluster"
  }
  description = "All Juju integration endpoints where the charm is the requirer"
}
