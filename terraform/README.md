# Terraform module for Loki solution

Deploy Loki with the [Juju Terraform provider](https://registry.terraform.io/providers/juju/juju/latest/docs). Separate workers run the individual roles by default; a monolithic worker runs all roles together. Both topologies need object storage. Supply an S3 endpoint and credentials to deploy `s3-integrator`, or relate an existing S3 provider.

<!-- BEGIN_TF_DOCS -->
## Requirements

| Name | Version |
| ---- | ------- |
| <a name="requirement_terraform"></a> [terraform](#requirement\_terraform) | >= 1.9 |
| <a name="requirement_juju"></a> [juju](#requirement\_juju) | >= 1.0 |

## Providers

| Name | Version |
| ---- | ------- |
| <a name="provider_juju"></a> [juju](#provider\_juju) | >= 1.0 |

## Modules

| Name | Source | Version |
| ---- | ------ | ------- |
| <a name="module_loki_coordinator"></a> [loki\_coordinator](#module\_loki\_coordinator) | ../coordinator/terraform | n/a |
| <a name="module_loki_worker"></a> [loki\_worker](#module\_loki\_worker) | ../worker/terraform | n/a |

## Resources

| Name | Type |
| ---- | ---- |
| [juju_access_secret.loki_s3_secret_access](https://registry.terraform.io/providers/juju/juju/latest/docs/resources/access_secret) | resource |
| [juju_application.s3_integrator](https://registry.terraform.io/providers/juju/juju/latest/docs/resources/application) | resource |
| [juju_integration.coordinator_to_s3_integrator](https://registry.terraform.io/providers/juju/juju/latest/docs/resources/integration) | resource |
| [juju_integration.coordinator_to_worker](https://registry.terraform.io/providers/juju/juju/latest/docs/resources/integration) | resource |
| [juju_secret.loki_s3_credentials_secret](https://registry.terraform.io/providers/juju/juju/latest/docs/resources/secret) | resource |

## Inputs

| Name | Description | Type | Default | Required |
| ---- | ----------- | ---- | ------- | :------: |
| <a name="input_anti_affinity"></a> [anti\_affinity](#input\_anti\_affinity) | Enable anti-affinity constraints. | `bool` | `true` | no |
| <a name="input_base"></a> [base](#input\_base) | The operating system on which to deploy. E.g. ubuntu@26.04. Check Charmhub for per-charm base support. | `string` | `"ubuntu@26.04"` | no |
| <a name="input_channel"></a> [channel](#input\_channel) | Channel that the applications are deployed from | `string` | n/a | yes |
| <a name="input_coordinator_config"></a> [coordinator\_config](#input\_coordinator\_config) | Map of the coordinator configuration options | `map(string)` | `{}` | no |
| <a name="input_coordinator_constraints"></a> [coordinator\_constraints](#input\_coordinator\_constraints) | String listing constraints for the coordinator application | `string` | `"arch=amd64"` | no |
| <a name="input_coordinator_resources"></a> [coordinator\_resources](#input\_coordinator\_resources) | The coordinator application's resources i.e., a resource revision number from CharmHub or a custom OCI image resource | `map(string)` | `{}` | no |
| <a name="input_coordinator_revision"></a> [coordinator\_revision](#input\_coordinator\_revision) | Revision number of the coordinator application | `number` | `null` | no |
| <a name="input_coordinator_storage_directives"></a> [coordinator\_storage\_directives](#input\_coordinator\_storage\_directives) | Map of storage used by the coordinator application, which defaults to 1 GB, allocated by Juju | `map(string)` | `{}` | no |
| <a name="input_coordinator_units"></a> [coordinator\_units](#input\_coordinator\_units) | Number of Loki coordinator units | `number` | `1` | no |
| <a name="input_model_uuid"></a> [model\_uuid](#input\_model\_uuid) | Reference to an existing model resource or data source for the model to deploy to | `string` | n/a | yes |
| <a name="input_s3_access_key"></a> [s3\_access\_key](#input\_s3\_access\_key) | S3 access-key credential. Set to null (along with s3\_endpoint and s3\_secret\_key) to skip deploying the S3 integrator. | `string` | `null` | no |
| <a name="input_s3_bucket"></a> [s3\_bucket](#input\_s3\_bucket) | Bucket name | `string` | `"loki"` | no |
| <a name="input_s3_endpoint"></a> [s3\_endpoint](#input\_s3\_endpoint) | S3 endpoint. When null, the S3 integrator is not deployed and the caller must handle storage integration externally. | `string` | `null` | no |
| <a name="input_s3_integrator_base"></a> [s3\_integrator\_base](#input\_s3\_integrator\_base) | The operating system on which to deploy. E.g. ubuntu@26.04. Check Charmhub for per-charm base support. | `string` | `"ubuntu@24.04"` | no |
| <a name="input_s3_integrator_channel"></a> [s3\_integrator\_channel](#input\_s3\_integrator\_channel) | Channel that the s3-integrator application is deployed from | `string` | `"2/stable"` | no |
| <a name="input_s3_integrator_config"></a> [s3\_integrator\_config](#input\_s3\_integrator\_config) | Map of the s3-integrator configuration options | `map(string)` | `{}` | no |
| <a name="input_s3_integrator_constraints"></a> [s3\_integrator\_constraints](#input\_s3\_integrator\_constraints) | String listing constraints for the s3-integrator application | `string` | `"arch=amd64"` | no |
| <a name="input_s3_integrator_name"></a> [s3\_integrator\_name](#input\_s3\_integrator\_name) | Name of the s3-integrator app | `string` | `"loki-s3-integrator"` | no |
| <a name="input_s3_integrator_revision"></a> [s3\_integrator\_revision](#input\_s3\_integrator\_revision) | Revision number of the s3-integrator application | `number` | `null` | no |
| <a name="input_s3_integrator_storage_directives"></a> [s3\_integrator\_storage\_directives](#input\_s3\_integrator\_storage\_directives) | Map of storage used by the s3-integrator application, which defaults to 1 GB, allocated by Juju | `map(string)` | `{}` | no |
| <a name="input_s3_integrator_units"></a> [s3\_integrator\_units](#input\_s3\_integrator\_units) | Number of S3 integrator units | `number` | `1` | no |
| <a name="input_s3_secret_key"></a> [s3\_secret\_key](#input\_s3\_secret\_key) | S3 secret-key credential. Set to null (along with s3\_endpoint and s3\_access\_key) to skip deploying the S3 integrator. | `string` | `null` | no |
| <a name="input_worker_resources"></a> [worker\_resources](#input\_worker\_resources) | The worker application's resources i.e., a resource revision number from CharmHub or a custom OCI image resource | `map(string)` | `{}` | no |
| <a name="input_worker_revision"></a> [worker\_revision](#input\_worker\_revision) | Revision number of the worker application | `number` | `null` | no |
| <a name="input_workers"></a> [workers](#input\_workers) | Map of worker roles to deploy. Use either 'all' alone or all three of 'backend', 'read', and 'write'. Each application is deployed with at least one unit. | <pre>map(object({<br/>    units              = optional(number, 1)<br/>    config             = optional(map(string), {})<br/>    constraints        = optional(string, "arch=amd64")<br/>    storage_directives = optional(map(string), {})<br/>    app_name           = optional(string)<br/>  }))</pre> | <pre>{<br/>  "backend": {},<br/>  "read": {},<br/>  "write": {}<br/>}</pre> | no |

## Outputs

| Name | Description |
| ---- | ----------- |
| <a name="output_app_names"></a> [app\_names](#output\_app\_names) | All application names which make up this product module |
| <a name="output_provides"></a> [provides](#output\_provides) | All Juju integration endpoints where the charm is the provider |
| <a name="output_requires"></a> [requires](#output\_requires) | All Juju integration endpoints where the charm is the requirer |
<!-- END_TF_DOCS -->

## Usage

### Microservices deployment (default)

By default, this module deploys three separate workers (`backend`, `read`, and `write`), each with 1 unit:

```hcl
module "loki" {
  source     = "git::https://github.com/canonical/loki-operators//terraform"
  model_uuid = juju_model.cos.uuid
  channel    = "dev/edge"

  s3_endpoint   = "https://s3.example.com"
  s3_access_key = "my-access-key"
  s3_secret_key = "my-secret-key"
}
```

To scale individual roles:

```hcl
module "loki" {
  source     = "git::https://github.com/canonical/loki-operators//terraform"
  model_uuid = juju_model.cos.uuid
  channel    = "dev/edge"

  workers = {
    backend = { units = 3, storage_directives = { "loki-persisted" = "50G" } }
    read    = { units = 2 }
    write   = { units = 2 }
  }

  s3_endpoint   = "https://s3.example.com"
  s3_access_key = "my-access-key"
  s3_secret_key = "my-secret-key"
}
```

See the [Loki worker charm configuration](https://github.com/canonical/loki-operators/blob/main/worker/charmcraft.yaml) for the components each role runs.

### Monolithic deployment

To deploy a single worker with all roles combined:

```hcl
module "loki" {
  source     = "git::https://github.com/canonical/loki-operators//terraform"
  model_uuid = juju_model.cos.uuid
  channel    = "dev/edge"

  workers = {
    all = { units = 3 }
  }

  s3_endpoint   = "https://s3.example.com"
  s3_access_key = "my-access-key"
  s3_secret_key = "my-secret-key"
}
```

> [!NOTE]
> Use either `all` alone or all three distributed roles (`backend`, `read`, and `write`). Each application is deployed with at least one unit.

### External storage backend (no S3 integrator)

To use an external S3 provider, leave `s3_endpoint`, `s3_access_key`, and `s3_secret_key` unset. The module skips the S3 integrator. Deploy your provider separately, then integrate it with the Loki coordinator's `s3` endpoint.

With Terraform, add a `juju_integration` for a provider in the same model. This example uses [SeaweedFS](https://github.com/sed-i/seaweedfs-k8s-operator) as a test provider:

```hcl
module "loki" {
  source     = "git::https://github.com/canonical/loki-operators//terraform"
  model_uuid = juju_model.cos.uuid
  channel    = "dev/edge"

  workers = {
    backend = { units = 2 }
    read    = { units = 2 }
    write   = { units = 2 }
  }
}

# Integrate the test provider's s3-credentials endpoint with the coordinator:
resource "juju_integration" "seaweedfs_loki" {
  model_uuid = juju_model.cos.uuid

  application {
    name     = "seaweedfs" # name of your external storage application
    endpoint = "s3-credentials"
  }

  application {
    name     = module.loki.app_names.loki_coordinator
    endpoint = module.loki.requires.s3
  }
}
```

You can also integrate an existing application with Juju after deploying the module:

1. Ensure the storage and Loki applications are available in the same model.
2. Integrate storage's `s3-credentials` endpoint with the coordinator's `s3` endpoint.

For storage in another model on the same controller, offer the provider's `s3-credentials` endpoint from the storage model. Consume that offer in the Loki model, then integrate it with the coordinator's `s3` endpoint. Verify either relation with `juju status --relations`.
