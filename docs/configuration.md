# Configuration schema (`config.yaml`)

> **Note.** The `config.yaml` schema below still applies to the deploy engine (`src/dpe`). For the settings of the control plane, workers and install modes (environment variables), see `.env.example`, the [deployment architecture](architecture/deployment.md) and the install guides in `docs/install/`.

DPE accepts YAML or JSON configuration files. Use `config/config.example.yaml` as the baseline.

## Top-level schema

| Field | Type | Required | Default | Notes |
|---|---|---:|---|---|
| `cloud_provider` | string | yes | none | `aws`, `gcp`, or `azure` |
| `allow_plaintext_secrets` | boolean | no | `false` | Keep `false` in production |
| `configuration_management` | string | yes | none | `ansible`, `puppet`, `scripts`, `shell`, `bash` |
| `data_platforms` | object | yes | none | Component toggles (`kafka`, `rdbms`, `elasticsearch`, `object_storage`, `spark`) |
| `observability` | object | no | `{backend: grafana}` in example | `backend` should be `grafana`, `opensearch`, or `elasticsearch` |
| `aws` | object | conditional | none | Required when `cloud_provider=aws` |
| `gcp` | object | conditional | none | Required when `cloud_provider=gcp` |
| `azure` | object | conditional | none | Required when `cloud_provider=azure` |

## `data_platforms`

| Field | Type | Required | Default |
|---|---|---:|---|
| `kafka` | boolean | yes | none |
| `rdbms` | boolean | yes | none |
| `elasticsearch` | boolean | yes | none |
| `object_storage` | boolean | yes | none |
| `spark` | boolean | yes | none |

## Provider fields

### `aws`

| Field | Type | Required |
|---|---|---:|
| `region` | string | no |
| `vpc_id` | string | no |
| `kafka_cluster_name` | string | no |
| `kafka_subnets` | array[string] | no |
| `kafka_kms_key_arn` | string | no |
| `rdbms_identifier` | string | no |
| `rdbms_username` | string | no |
| `rdbms_password` | secret mapping/string* | yes |
| `rdbms_subnet_group` | string | no |
| `rdbms_security_groups` | array[string] | no |
| `elasticsearch_domain_name` | string | no |
| `bucket_name` | string | no |
| `emr_name` | string | no |
| `emr_service_role` | string | no |
| `emr_job_flow_role` | string | no |

### `gcp`

| Field | Type | Required |
|---|---|---:|
| `project` | string | no |
| `region` | string | no |
| `zone` | string | no |
| `network` | string | no |
| `streaming_topic_name` | string | no |
| `rdbms_name` | string | no |
| `rdbms_username` | string | no |
| `rdbms_password` | secret mapping/string* | yes |
| `rdbms_database_name` | string | no |
| `elasticsearch_vm_name` | string | no |
| `bucket_name` | string | no |
| `spark_cluster_name` | string | no |

### `azure`

| Field | Type | Required |
|---|---|---:|
| `location` | string | no |
| `resource_group_name` | string | no |
| `eventhub_namespace_name` | string | no |
| `eventhub_name` | string | no |
| `rdbms_name` | string | no |
| `rdbms_admin_username` | string | no |
| `rdbms_admin_password` | secret mapping/string* | yes |
| `storage_account_name` | string | no |

\* Plaintext string secrets are rejected unless `allow_plaintext_secrets: true`.

## Secret model (`secret_ref` / `value_from_env`)

Every required database password field must be one of the following mappings:

```yaml
rdbms_password:
  value_from_env: DPE_RDBMS_PASSWORD
```

or

```yaml
rdbms_password:
  secret_ref: aws-secretsmanager://dpe/dev/rdbms/password
```

Supported `secret_ref` schemes:

- `aws-secretsmanager://`
- `gcp-secretmanager://`
- `azure-keyvault://`

Current behavior:

- `value_from_env` is validated and resolved at runtime.
- `secret_ref` is syntax-validated but not runtime-resolved yet.
