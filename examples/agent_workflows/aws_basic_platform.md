# AWS Basic Platform Agent Workflow Example

## Sample requirement input
- use_case: "Event ingestion and analytics"
- cloud_provider: aws
- environment_type: production
- expected_data_volume_gb_per_day: 250
- retention_days: 180
- availability_target: 99.9%
- budget_preference: balanced
- compliance_requirements: ["SOC2"]
- preferred_components: ["kafka", "rdbms", "object_storage"]

## Generated blueprint (sample)
- components: kafka, rdbms, object_storage
- observability_backend: grafana
- requires_approval: true
- deployment_notes: proposal-only, approve before apply

## Generated DPE config (sample)
```yaml
cloud_provider: aws
data_platforms:
  kafka: true
  rdbms: true
  elasticsearch: false
  object_storage: true
  spark: false
configuration_management: ansible
observability:
  backend: grafana
aws:
  rdbms_password:
    value_from_env: DPE_RDBMS_PASSWORD
```

## Security findings (sample)
- Production workflow requires explicit approval.
- Secret values must use secret references.
- Avoid public-network exposure by default.

## Approval requirement
- required: true
- reason: production workflow requires explicit approval.

## Notes
Agents generate and validate proposals only; infrastructure apply is not executed by agents.
