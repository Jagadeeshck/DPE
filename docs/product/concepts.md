# Concepts and glossary
Terms follow the product requirements. Names in code font are the identifiers you see in the API.

## Organization
| Term | Meaning |
|---|---|
| Tenant | An organization account that owns its users, workspaces, connections and resources, isolated from every other tenant. The tenant is taken from your credential, never from a request field. A suspended tenant is read-only |
| Workspace | A container inside a tenant that groups projects |
| Project | A logical data platform inside a workspace |
| Environment | A deployment context such as dev, stage or prod inside a project |
| Promotion_Path | The ordered list of environments a Blueprint must pass before production (`/v1/projects/{id}/promotion-path`) |
| Role | One of viewer, builder, approver, admin. Roles are cumulative in the console |

## Building
| Term | Meaning |
|---|---|
| Blueprint | A versioned desired-state definition of a platform. Saving creates a new immutable version. Each version has a content fingerprint used by promotion |
| Component | A deployable capability: streaming, relational database, search, object storage, compute or observability |
| Provider_Adapter | The module that renders a Blueprint for one cloud. Shown as Preview until validated on a real account |
| Cloud_Connection | A tenant-owned link to a cloud account, holding a secret reference and non-secret metadata. Never a raw secret |
| Tenant_Account | A customer-owned cloud account that you supply. DPE does not create accounts |
| State_Backend | Where Terraform state and locks live for one account and environment. The default is storage in your own account (`tenant_account`) |
| Secret_Reference | A pointer to a secret in a secret manager. DPE stores references only |
| Policy_Engine | Evaluates a Blueprint and plan against rules. A blocking failure prevents approval and names the rule and a fix |

## Change and governance
| Term | Meaning |
|---|---|
| Deployment_Run | The record of one plan, apply or destroy. Terminal runs never change |
| Approval | An explicit decision that authorizes one apply or destroy of one planned run. It must match the action and the Blueprint version |
| Change_Request | A governed record of a proposed change with its Blueprint version, plan, policy results, cost and approvals. Kinds include normal and break_glass |
| Governance_Profile | Per-environment rules: required approvers, change windows, freezes, ticket requirement, standing approvals, drift schedule, predecessor rule |
| Change_Window | A time range in which changes are allowed |
| Freeze | A period in which changes to an environment are blocked |
| Break-glass | An emergency change that needs one admin approval and a reason. It skips the window, freeze, approver count and ticket conditions, but not rules marked non-overridable. It is reviewed afterwards |
| Standing_Approval | An advance, time-limited approval for low-risk runbook actions. Refused for environments whose profile disallows it, which is the default for production |
| Evidence bundle | A record of plan, policy results, approvals, cost, logs and ticket, stored when a change request closes |
| Drift | Difference between deployed infrastructure and the Blueprint. Detection records findings and never applies |

## Observe and fix
| Term | Meaning |
|---|---|
| Observability_Backend | The store behind monitoring. For the pilot, Elasticsearch and Kibana 9.6 used directly |
| Observability_Gateway | The API service that queries the backend with your tenant filter. The browser never calls the backend |
| Platform_Resource | A monitored thing: a component DPE deployed or a connected asset |
| Incident | A detected problem on a resource. States: open, acknowledged, cleared, resolved |
| Remediation_Action | A proposed change that addresses an incident. Selecting it creates a new Blueprint version and a plan. Nothing is applied automatically |
| SLO, Alert_Rule, Alert_Zero, Night_Shift | Reliability concepts from the spec. Their records are held in process memory in this release (see [known-limitations.md](known-limitations.md)) |
| DataObs | The later, Elasticsearch-native observability product for quality, lineage and pipelines |

## External platforms
| Term | Meaning |
|---|---|
| External_Platform | An existing platform such as Snowflake that you want to reach through DPE |
| Connector | The module that implements access for one External_Platform. Snowflake is first, in Preview |
| Access_Request | A user's request for read, write or read_write access of a defined scope |
| Access_Grant | The approved, time-limited permission that results. It comes up for periodic review |

## Platform
| Term | Meaning |
|---|---|
| Audit_Event | An append-only record of an action, chained by hash per tenant |
| Quota and usage | Per-tenant limits (projects, environments, concurrent_runs, agent_calls) and metered consumption |
| Install_Mode | Kubernetes with Helm, docker-compose, or VMs with Ansible and systemd |
| Pilot_Release | v0.1.0-pilot, validated on AWS with one pilot tenant |

---
*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*
