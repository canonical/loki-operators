# Preserve existing distributed workers and their relations during upgrades.
moved {
  from = module.loki_backend
  to   = module.loki_worker["backend"]
}

moved {
  from = module.loki_read
  to   = module.loki_worker["read"]
}

moved {
  from = module.loki_write
  to   = module.loki_worker["write"]
}

moved {
  from = juju_integration.coordinator_to_backend
  to   = juju_integration.coordinator_to_worker["backend"]
}

moved {
  from = juju_integration.coordinator_to_read
  to   = juju_integration.coordinator_to_worker["read"]
}

moved {
  from = juju_integration.coordinator_to_write
  to   = juju_integration.coordinator_to_worker["write"]
}

# Existing module-managed S3 resources are now conditional.
moved {
  from = juju_secret.loki_s3_credentials_secret
  to   = juju_secret.loki_s3_credentials_secret[0]
}

moved {
  from = juju_access_secret.loki_s3_secret_access
  to   = juju_access_secret.loki_s3_secret_access[0]
}

moved {
  from = juju_application.s3_integrator
  to   = juju_application.s3_integrator[0]
}

moved {
  from = juju_integration.coordinator_to_s3_integrator
  to   = juju_integration.coordinator_to_s3_integrator[0]
}
