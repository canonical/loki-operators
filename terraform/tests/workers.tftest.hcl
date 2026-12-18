mock_provider "juju" {}

variables {
  model_uuid = "00000000-0000-0000-0000-000000000000"
  channel    = "dev/edge"
}

# --- default: three workers (backend, read, write) ---

run "default_workers" {
  command = plan

  assert {
    condition     = length(module.loki_worker) == 3
    error_message = "Expected 3 worker modules with default workers config"
  }

  assert {
    condition     = length(juju_integration.coordinator_to_worker) == 3
    error_message = "Expected 3 coordinator-to-worker integrations"
  }

  assert {
    condition     = output.app_names.loki_backend == "loki-backend" && output.app_names.loki_read == "loki-read" && output.app_names.loki_write == "loki-write"
    error_message = "Expected default worker app_names in output"
  }
}

# --- monolithic mode: single worker with role-all ---

run "monolithic_mode" {
  command = plan

  variables {
    workers = {
      all = {}
    }
  }

  assert {
    condition     = length(module.loki_worker) == 1
    error_message = "Expected 1 worker module in monolithic mode"
  }

  assert {
    condition     = length(juju_integration.coordinator_to_worker) == 1
    error_message = "Expected 1 coordinator-to-worker integration in monolithic mode"
  }

  assert {
    condition     = module.loki_worker["all"].app_name == "loki-all"
    error_message = "Expected monolithic worker app_name to be loki-all"
  }

  assert {
    condition     = output.app_names.loki_all == "loki-all"
    error_message = "Expected loki_all in app_names output"
  }
}

# --- custom units per worker ---

run "custom_units" {
  command = plan

  variables {
    workers = {
      backend = { units = 3 }
      read    = { units = 2 }
      write   = { units = 5 }
    }
  }

  assert {
    condition     = length(module.loki_worker) == 3
    error_message = "Expected all three distributed workers."
  }

  assert {
    condition     = module.loki_worker["backend"].units == 3
    error_message = "Expected backend worker planned with 3 units"
  }

  assert {
    condition     = module.loki_worker["read"].units == 2
    error_message = "Expected read worker planned with 2 units"
  }

  assert {
    condition     = module.loki_worker["write"].units == 5
    error_message = "Expected write worker planned with 5 units"
  }
}

# --- custom app_name override ---

run "custom_app_name" {
  command = plan

  variables {
    workers = {
      backend = { app_name = "my-backend" }
      read    = {}
      write   = {}
    }
  }

  assert {
    condition     = module.loki_worker["backend"].app_name == "my-backend"
    error_message = "Expected custom app_name to be used"
  }

  assert {
    condition     = module.loki_worker["read"].app_name == "loki-read"
    error_message = "Expected default app_name loki-read"
  }
}
