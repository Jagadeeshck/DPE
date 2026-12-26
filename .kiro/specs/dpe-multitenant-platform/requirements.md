# Requirements Document

## Introduction

DPE (Data Platforms Engine) today is a Terraform/Ansible/Puppet framework with a Python deploy engine (`src/dpe`), an MVP FastAPI control plane (`src/dpe_api`, in-memory store, token auth with four roles, plan/approve/apply flow, audit events, policy evaluation), a deterministic agent layer (`src/dpe_agents`), and a React wizard frontend (`frontend/`). Terraform exists for AWS, GCP and Azure; Azure is partial and networking is omitted. The roadmap lists multi-tenant SaaS as a non-goal for the MVP.

This spec turns DPE into a full product: a multi-tenant platform that lets any organization provision data platforms (streaming, relational databases, search, object storage, compute) in its chosen cloud, starting with AWS, GCP and Azure and later adding other clouds and on-premises VMware. DPE is the single console for the data world: users build platforms, monitor them, analyze them and fix them without leaving DPE. Observability is built in and is provided by DataObs, a multi-tenant, Elasticsearch-native, OpenTelemetry-based data observability product (https://github.com/Jagadeeshck/DataObs). DataObs capabilities are surfaced inside the DPE Frontend rather than in a separate application. The work is split into independently owned workstreams so that multiple coding agents can deliver in parallel, and the repository gets Kiro steering files, skills, hooks and agent definitions to support that.

## Glossary

- **DPE_Platform**: The complete DPE product, comprising Control_Plane, Frontend, Agent_Layer, Worker_Layer, State_Store and Provider_Adapters.
- **Control_Plane**: The FastAPI backend (`dpe_api`) that owns projects, environments, blueprints, deployments, approvals and audit.
- **Frontend**: The React console (`frontend/`) used by tenant users.
- **Agent_Layer**: The set of DPE agents (`dpe_agents`) that propose, validate and explain, but never apply.
- **Worker_Layer**: The asynchronous executors that run Terraform and configuration management jobs.
- **State_Store**: The persistent database holding all tenant data and the audit trail.
- **Tenant**: An organization account that owns users, workspaces, cloud connections and resources, isolated from every other Tenant.
- **Tenant_Context**: The Tenant identity derived from the authenticated credential for each request or job.
- **Workspace**: A container within a Tenant that groups Projects.
- **Project**: A logical data platform unit within a Workspace.
- **Environment**: A deployment context (for example dev, stage, prod) within a Project.
- **Blueprint**: A versioned desired-state definition of a data platform.
- **Component**: A deployable capability such as streaming, relational database, search, object storage, compute or observability.
- **Provider_Adapter**: A module implementing the Provider_Contract for one target (AWS, Azure, GCP, or a later target: VMware, IBM Cloud, Oracle Cloud Infrastructure).
- **Provider_Contract**: The versioned interface and conformance test suite that every Provider_Adapter must satisfy.
- **Cloud_Connection**: A Tenant-owned, secret-reference-based link to a cloud account, subscription, project or on-premises endpoint.
- **Secret_Reference**: A pointer to secret material in a secret manager, or an environment variable in local development. Raw values are never stored.
- **Deployment_Run**: An immutable record of a validate, plan or apply execution.
- **Approval**: An explicit user decision authorizing an apply.
- **Audit_Event**: An append-only record of an action by a user, agent or system.
- **Policy_Engine**: The component that evaluates Blueprints and plans against policy-as-code rules.
- **DataObs**: The Elasticsearch-based observability product that DPE embeds for telemetry, data quality, lineage and incidents.
- **Observability_Integration**: The DPE module that deploys DataObs collection and wires each provisioned Component to it.
- **Workstream**: An independently owned slice of the product, assigned to one coding agent, with defined file ownership and interfaces.
- **Coding_Agent**: A Kiro agent definition scoped to one Workstream.
- **Steering_File**: A markdown file in `.kiro/steering/` that gives Kiro persistent project context.
- **Skill**: A reusable Kiro instruction package for a recurring task type.
- **Usage_Record**: A metered record of tenant resource consumption.
- **Observability_Module**: The part of the Frontend that presents DataObs data (health, streams, pipelines, data quality, lineage, incidents) inside the DPE console.
- **Observability_Gateway**: The Control_Plane service that proxies tenant-scoped Observability_Backend queries and injects the Tenant_Context, so the Frontend never calls the Observability_Backend directly.
- **Observability_Backend**: The store and analysis engine for telemetry. For the Pilot_Release it is Elasticsearch and Kibana 9.6 used directly. DataObs is added later behind the same Observability_Gateway.
- **Pilot_Release**: The first release (`v0.1.0-pilot`), validated end to end on AWS with one pilot Tenant.
- **Install_Mode**: A supported way to run DPE itself: Kubernetes with the Helm chart, a single host with docker-compose, or a self-managed installation on virtual machines without containers.
- **Incident**: A DataObs-detected problem on a Component or data asset.
- **Remediation_Action**: A proposed, approvable change that addresses an Incident, such as a scale-up, restart or configuration change, executed as a Deployment_Run.
- **Tenant_Account**: A customer-owned cloud account, subscription, project or on-premises endpoint. A Tenant either supplies an existing one or has DPE create one through Account_Vending.
- **Account_Vending**: The governed creation of a new Tenant_Account inside the customer's own organization (for AWS, AWS Organizations or Control Tower in the customer's management account), run as plan, approval and apply.
- **Role**: A named set of permissions with a tenant scope (one Tenant, a list of Tenants, or all Tenants), as in Elasticsearch roles. Built-in roles are viewer, builder, approver and admin.
- **Role_Grant**: The assignment of a Role to a user, either directly or through a role mapping rule.
- **Admin_Console**: The part of the Frontend for platform and Tenant administration, configuration and DPE's own monitoring.
- **Routable_VPC**: The network that uses a customer-supplied CIDR routable from the customer network and holds only ingress, egress and connectivity endpoints.
- **Isolated_VPC**: The network with a non-routable CIDR (default `100.64.0.0/16`) that holds all provisioned infrastructure.
- **Capability_Catalog**: The list of platform capabilities (streaming, object storage, processing, relational database, search, AI and machine learning, query, ETL, containers) mapped to the native service of each cloud.
- **Baseline_Platform**: The set of capabilities DPE builds when a Tenant selects no services: streaming, object storage, processing, relational database and search.
- **Telemetry_Profile**: The generated collection and shipping configuration that sends a provisioned service's metrics, logs and traces to the Tenant's Elasticsearch indices.
- **Marketplace_Product**: An installable add-on packaged with a signed manifest and offered through the marketplace.
- **State_Backend**: The location and mechanism holding Terraform state and execution for one Tenant_Account and Environment. Supported strategies are tenant-account storage, a Tenant-supplied Terraform workspace, and platform-managed storage for local development.
- **Governance_Profile**: A per-Environment set of rules for approvals, change windows, promotion and evidence requirements.
- **Change_Request**: A governed record that proposes a change to an Environment and carries its Blueprint version, plan, policy results, cost estimate and approvals.
- **Promotion**: The movement of a Blueprint version from one Environment to the next in a Promotion_Path, toward production.
- **Promotion_Path**: The ordered list of Environments (for example dev, stage, prod) that a Blueprint version must pass through before production.
- **Change_Window**: A time range during which changes to an Environment are allowed or blocked.
- **ServiceNow_Integration**: The optional Tenant-configured connection to ServiceNow used to create, read and update change tickets.
- **Implementation_Package**: A document set generated for a Change_Request containing the implementation plan, rollback plan, Blueprint diff, test evidence and risk summary, in a format that ServiceNow can import.
- **Delivery_Event**: A record of a CI/CD, DevOps or DevSecOps occurrence, such as a pipeline run, build, test result, security scan or deployment.
- **Security_Finding**: A result from a DevSecOps tool, such as static analysis, dependency, container image, infrastructure-as-code or secret scanning.
- **DORA_Metrics**: Deployment frequency, lead time for changes, change failure rate and time to restore service.
- **Alert_Rule**: An Elasticsearch/Kibana rule that evaluates data and produces alerts.
- **SLO**: A service level objective with a target, a window and an error budget for a Platform_Resource.
- **Alert_Zero**: The operating goal of reducing alerts to only actionable, deduplicated items by correlating, grouping and suppressing noise.
- **Night_Shift**: Automated out-of-hours operations that triage, enrich and, within granted limits, remediate Incidents, then hand over a report to the on-call team.
- **Standing_Approval**: An advance, time-limited Approval by an approver that authorizes a defined set of low-risk runbook actions within a defined scope.
- **External_Platform**: An existing data platform outside DPE-provisioned infrastructure, such as Snowflake, Databricks, BigQuery or Redshift, that a Tenant wants to connect to.
- **Connector**: A DPE module that implements the Connector_Contract for one External_Platform.
- **Connector_Contract**: The versioned interface that every Connector satisfies, covering capabilities, access modes, grant and revoke operations, health checks and telemetry.
- **Connector_Plugin**: A Connector packaged with a signed manifest so that it can be installed without changing the Control_Plane.
- **Access_Request**: A Tenant user's request, submitted through DPE, for access of a defined mode and scope to an External_Platform.
- **Access_Grant**: The approved, time-limited permission created from an Access_Request.
- **Access_Mode**: The kind of access, one of read, write or read_write.
- **Access_Scope**: The set of objects covered by an Access_Request, such as databases, schemas, tables or warehouses.
- **Branding_Standard**: The KJC InfoTech visual identity, covering logo, name usage, colors, and legal notices.
- **Design_System**: The shared set of UI tokens, themes and components used by the Frontend.
- **Break_Glass**: An emergency change path that bypasses the normal Promotion_Path and requires post-change review.
- **Platform_Resource**: A Component instance that DPE provisioned or discovered, shown with its health and telemetry.

## Requirements

### Requirement 1: Tenant Management and Isolation

**User Story:** As a platform operator, I want each organization isolated as a Tenant, so that no organization can see or affect another organization's data or resources.

#### Acceptance Criteria

1. WHEN a platform administrator creates a Tenant, THE Control_Plane SHALL persist the Tenant with a unique identifier and an initial administrator user.
2. THE Control_Plane SHALL derive the Tenant_Context from the authenticated credential for every request.
3. THE State_Store SHALL associate every tenant-owned record with exactly one Tenant identifier.
4. WHEN a request references a resource owned by a different Tenant, THE Control_Plane SHALL respond as though the resource does not exist.
5. THE Worker_Layer SHALL execute each job with the Tenant_Context of the Deployment_Run that created it.
6. THE Worker_Layer SHALL use a separate working directory and State_Backend location for each Tenant, Project and Environment combination.
7. IF a client supplies a Tenant identifier in a request body or path that differs from the Tenant_Context, THEN THE Control_Plane SHALL reject the request.
8. WHEN a Tenant is suspended, THE Control_Plane SHALL reject new write requests and new Deployment_Runs for that Tenant.
9. THE DPE_Platform SHALL scope every DataObs index, query and dashboard to a single Tenant.

### Requirement 2: Authentication and Role-Based Access Control

**User Story:** As a tenant administrator, I want to manage who can view, build, approve and administer, so that sensitive actions are limited to the right people.

#### Acceptance Criteria

1. THE Control_Plane SHALL authenticate users through OpenID Connect, local accounts, JWT bearer tokens and static API tokens, through ordered authentication realms.
2. THE Control_Plane SHALL provide the built-in Roles viewer, builder, approver and admin, and SHALL let administrators create custom Roles from the permission list. Each Role carries a tenant scope, and a user SHALL access only the data of the Tenants in the scope of the user's Role_Grants.
3. WHEN a user without the approver role attempts to approve a Deployment_Run, THE Control_Plane SHALL reject the request with an authorization error.
4. WHERE a Tenant enables separation of duties, THE Control_Plane SHALL reject an Approval made by the same user who requested the Deployment_Run.
5. IF a credential is missing, expired or invalid, THEN THE Control_Plane SHALL reject the request with an authentication error.
6. WHERE a Tenant configures a single sign-on identity provider, THE Control_Plane SHALL map identity provider group claims to Roles.
7. THE Control_Plane SHALL disable unauthenticated access in every deployment mode except an explicit local development setting.
8. THE Control_Plane SHALL identify the Tenant first, then run only that Tenant's authentication realms in their configured order, trying only the realms that handle the credential type. WHEN a realm recognises a credential and finds it invalid, THE Control_Plane SHALL stop the chain and reject the request, and a credential that no realm recognises SHALL receive the same generic authentication error.
9. THE Control_Plane SHALL derive the Tenant of a bearer token from the realm record bound to its issuer and audience, never from the request.
10. THE Control_Plane SHALL map realm identities to Tenant roles through role mapping rules over realm name, user name, email and claims, SHALL grant the highest role among the matching rules, and SHALL grant no access to an identity that matches no rule.
11. THE native realm SHALL store passwords as argon2id hashes, require at least 12 characters, compare in constant time, lock an account after repeated failures, rate limit attempts per account and per address, and return the same response for an unknown user as for a wrong password.
12. THE native realm SHALL issue access tokens that expire within 15 minutes and refresh tokens that rotate on every use, and WHEN a rotated refresh token is presented again THE Control_Plane SHALL revoke the whole token family. A password change SHALL revoke the user's sessions.
13. THE Control_Plane SHALL let every local user enrol TOTP and recovery codes later from the user profile, and SHALL NOT require MFA for Tenant users unless the Tenant's MFA policy names one of their Roles. THE Control_Plane SHALL require MFA for platform operators. THE Control_Plane SHALL never store, log or return a password, token, TOTP secret or recovery code after the one-time display.
14. WHERE a Tenant sets its native login policy to `enabled`, `break_glass_only` or `disabled`, THE Control_Plane SHALL apply it to local login, and an invalid stored value SHALL be treated as `disabled`.
15. THE Control_Plane SHALL run a separate platform realm chain for platform operators, and a platform token SHALL never be accepted for a Tenant route or the reverse.
16. THE Control_Plane SHALL require every OIDC and JWT realm to have an (issuer, audience) pair that is unique across all Tenants, and WHEN a pair is already bound THE Control_Plane SHALL reject the realm with a generic 409 that does not name the other Tenant.
17. THE Control_Plane SHALL create the first platform administrator and the default Tenant's first administrator at install with a one-time password that is shown once and must be changed at first login, and SHALL provide a host-side password reset that needs database access, has no HTTP route and writes an audit event.
18. THE Control_Plane SHALL sign users in with a user name and password only. WHEN a user has Role_Grants for more than one Tenant, THE Frontend SHALL let the user pick the active Tenant from those grants, and each issued token SHALL be bound to exactly one Tenant.
19. A Tenant administrator SHALL create Roles scoped only to the administrator's own Tenant. Only a platform administrator SHALL create a Role whose scope covers more than one Tenant or all Tenants.
20. WHERE a Tenant sets an MFA policy that requires MFA for named Roles, THE Control_Plane SHALL require MFA enrolment before issuing a token to a user holding one of those Roles.
21. IF a user enters a Tenant that does not exist, THEN THE Frontend SHALL show a generic sign-in error that does not reveal whether the Tenant exists.
22. THE Frontend SHALL show MFA enrolment as a QR code together with the manual key.

### Requirement 3: Persistent State and Audit Trail

**User Story:** As a compliance officer, I want durable state and a tamper-evident audit trail, so that every platform change can be traced to a person or agent.

#### Acceptance Criteria

1. THE State_Store SHALL persist Workspaces, Projects, Environments, Blueprints, Deployment_Runs, Approvals, Cloud_Connections, agent tasks and Audit_Events in a relational database.
2. THE State_Store SHALL apply schema changes only through versioned, forward-only migrations.
3. WHEN any user, agent or system action changes a resource, THE Control_Plane SHALL append an Audit_Event containing actor, action, resource, Tenant and timestamp.
4. THE Control_Plane SHALL expose Audit_Events only as append and read operations.
5. WHEN a Deployment_Run reaches a terminal status, THE Control_Plane SHALL make the Deployment_Run record immutable.
6. WHEN a client requests Audit_Events, THE Control_Plane SHALL return only Audit_Events of the requesting Tenant.
7. WHEN a restart of the Control_Plane occurs, THE State_Store SHALL retain all previously committed records.

### Requirement 4: Secrets and Cloud Connections

**User Story:** As a tenant administrator, I want to connect my cloud accounts without handing DPE raw credentials, so that my accounts stay secure.

#### Acceptance Criteria

1. THE Control_Plane SHALL store Cloud_Connections only as Secret_References and non-secret metadata.
2. WHEN a user creates a Cloud_Connection, THE Control_Plane SHALL verify access through a read-only check before marking it active.
3. THE Control_Plane SHALL support federated or role-assumption credentials for AWS, GCP and Azure.
4. THE DPE_Platform SHALL omit raw secret values from API responses, logs, Audit_Events and agent inputs and outputs.
5. THE Worker_Layer SHALL resolve a Secret_Reference only within the job that needs it and only with the job's Tenant_Context.
6. IF a Secret_Reference cannot be resolved, THEN THE Worker_Layer SHALL fail the job with an error that does not contain the secret value.
7. WHERE the Secret_Reference uses `value_from_env`, THE Control_Plane SHALL allow it only in a local development mode.
8. THE Control_Plane SHALL permit a Cloud_Connection to be used only by Projects of the owning Tenant.

### Requirement 5: Provider Contract and Multi-Cloud Provisioning

**User Story:** As a platform builder, I want the same blueprint to deploy on AWS, GCP or Azure, so that I can choose a cloud without rewriting my platform definition.

#### Acceptance Criteria

1. THE DPE_Platform SHALL define a Provider_Contract that specifies Component types, input schema, output schema, supported modes and a conformance test suite.
2. THE DPE_Platform SHALL provide Provider_Adapters for AWS, GCP and Azure that each pass the Provider_Contract conformance tests.
3. THE Provider_Adapter for each cloud SHALL support the Component types streaming, relational database, search, object storage, compute and observability.
4. WHEN a Blueprint selects a cloud provider, THE Control_Plane SHALL resolve each Component to the matching Provider_Adapter.
5. WHEN a Provider_Adapter is added, THE DPE_Platform SHALL require no change to the Control_Plane or Frontend beyond registering the adapter.
6. IF a Blueprint requests a Component or mode that the selected Provider_Adapter does not support, THEN THE Control_Plane SHALL reject the Blueprint with an error naming the unsupported Component and provider.
7. THE Provider_Adapter for each cloud SHALL create network resources (virtual network, subnets and security rules) with private access by default.
8. THE Provider_Adapter for each cloud SHALL tag or label every resource with Tenant, Project and Environment identifiers.
9. THE Provider_Adapter for Azure SHALL reach feature parity with the AWS and GCP Provider_Adapters, including networking and observability.

### Requirement 6: Extensibility to Additional Targets

**User Story:** As a product owner, I want to add other clouds and on-premises VMware later, so that DPE serves organizations regardless of where they run. The order after the AWS Pilot_Release is Azure, GCP, VMware, IBM Cloud, then Oracle Cloud Infrastructure.

#### Acceptance Criteria

1. THE DPE_Platform SHALL load Provider_Adapters through a registry keyed by provider identifier.
2. WHERE a Provider_Adapter targets VMware, IBM Cloud or Oracle Cloud Infrastructure, THE Provider_Adapter SHALL implement the same Provider_Contract as the AWS, Azure and GCP adapters.
3. WHEN a new Provider_Adapter is submitted, THE DPE_Platform SHALL run the Provider_Contract conformance suite against it in continuous integration.
4. THE Frontend SHALL list available providers from the registry and not from a hard-coded list.
5. WHERE a Provider_Adapter declares a capability as unsupported, THE Frontend SHALL hide or disable the corresponding Component option.
6. WHERE a Provider_Adapter has not been validated against a real account, THE Frontend SHALL label that provider as preview.

### Requirement 7: Blueprints, Validation and Policy

**User Story:** As a platform builder, I want validated and policy-checked blueprints, so that I find problems before anything is deployed.

#### Acceptance Criteria

1. WHEN a user submits a Blueprint, THE Control_Plane SHALL validate it against the schema and Provider_Contract and return all errors found.
2. THE Control_Plane SHALL store each Blueprint change as a new immutable version.
3. THE Policy_Engine SHALL evaluate Blueprints and plan outputs against policy-as-code rules before an Approval can be granted.
4. WHERE a Tenant defines custom policies, THE Policy_Engine SHALL apply them in addition to the platform default policies.
5. IF a policy with blocking severity fails, THEN THE Control_Plane SHALL prevent the Deployment_Run from being approved.
6. WHEN a policy fails, THE Control_Plane SHALL return the rule identifier and a remediation message.

### Requirement 8: Deployment Lifecycle and Safety

**User Story:** As an approver, I want plan, approval and apply as separate steps, so that nothing changes in a cloud account without explicit consent.

#### Acceptance Criteria

1. WHEN a user requests a plan, THE Control_Plane SHALL create a Deployment_Run with action plan and queue it for the Worker_Layer.
2. THE Control_Plane SHALL accept an apply request only when an approved Approval references the plan that the apply will execute.
3. IF the Blueprint version differs from the planned version, THEN THE Control_Plane SHALL reject the apply request.
4. THE Worker_Layer SHALL execute plan and apply jobs asynchronously from API requests.
5. WHEN a user cancels a queued or running job, THE Worker_Layer SHALL stop the job and record the cancellation.
6. WHEN a job fails with a retryable error, THE Worker_Layer SHALL retry the job up to a configured limit.
7. THE Worker_Layer SHALL capture structured logs for each Deployment_Run and make them retrievable through the Control_Plane.
8. THE DPE_Platform SHALL prevent any agent from invoking an apply.
9. WHEN a Deployment_Run completes, THE Control_Plane SHALL expose its outputs, with sensitive outputs redacted.
10. WHEN a user requests a destroy, THE Control_Plane SHALL require a separate Approval of type destroy.

### Requirement 9: Built-in Observability

**User Story:** As a platform owner, I want every platform I provision to be observable from day one, so that I can see health, data quality and lineage without extra setup.

#### Acceptance Criteria

1. WHEN a Blueprint is deployed, THE Observability_Integration SHALL deploy an OpenTelemetry collector configuration that sends telemetry to the Tenant's Observability_Backend.
2. THE Observability_Integration SHALL enable observability by default for every Project, with an explicit opt-out that is recorded in an Audit_Event.
3. WHEN a Component is provisioned, THE Observability_Integration SHALL register it with the Observability_Backend, including Tenant, Project, Environment and Component identifiers.
4. THE Observability_Integration SHALL run the Observability_Backend as a multi-tenant service in which every telemetry document, index, query and monitor is bound to one Tenant.
5. WHERE a Tenant requires dedicated storage, THE Observability_Integration SHALL provision a dedicated Elasticsearch and Kibana deployment for that Tenant in the Tenant's chosen target.
6. THE Observability_Integration SHALL provide default monitors for Kafka consumer lag, database health, search cluster health and job failures.
7. WHEN a Deployment_Run changes state, THE Control_Plane SHALL emit OpenTelemetry traces and metrics for that run to the Observability_Backend.
8. THE Observability_Gateway SHALL apply the Tenant_Context to every Observability_Backend query and reject any query that would read another Tenant's data.
9. THE Frontend SHALL obtain all observability data through the Observability_Gateway and not by direct calls to the Observability_Backend.
10. IF the Observability_Backend is unreachable, THEN THE Observability_Integration SHALL report the observability status as degraded without failing the Deployment_Run.
11. THE Observability_Integration SHALL support Elasticsearch and Kibana 9.6 used directly as the Observability_Backend, and SHALL use it for the Pilot_Release.
12. WHEN DataObs is added, THE Observability_Integration SHALL place it behind the same Observability_Gateway and tenant-scoped index patterns, so no telemetry migration and no Frontend change is needed.
13. WHILE the Observability_Backend is Elasticsearch used directly, THE Frontend SHALL hide the data quality, lineage and pipeline views and SHALL state that they arrive with DataObs.
14. WHERE bundled mode is selected for the Pilot_Release, THE Platform SHALL provide a single-node Elasticsearch and Kibana 9.6 in each of the Kubernetes, single-host and VM install modes, with TLS and authentication enabled and no anonymous access.
15. THE Platform SHALL start the Elastic trial license only on explicit operator action, and SHALL NOT start it by default.
16. THE Observability_Gateway status SHALL report the license type, status and expiry date.
17. THE Observability_Gateway SHALL enable alerting, SLO and anomaly capabilities only when both the Elasticsearch version and the license allow them, and SHALL report the reason for each disabled capability.
18. IF the license expires or is Basic, THEN THE Platform SHALL degrade gracefully: disable the dependent capabilities, show a notice in the Frontend, keep stored data and not fail Deployment_Runs.
19. THE Platform SHALL use customer-supplied Elasticsearch and Kibana endpoints in production, and SHALL mark the bundled cluster as pilot only.
20. THE Platform SHALL use only official Elastic images and packages, pinned by version and digest or checksum, and SHALL NOT rebuild or re-host them.

### Requirement 10: Agent Layer

**User Story:** As a platform builder, I want assistants that recommend, review and explain, so that I can design a platform without deep expertise.

#### Acceptance Criteria

1. THE Agent_Layer SHALL provide requirement, architecture, cost, security, IaC, validation and operations agents.
2. WHEN an agent runs, THE Agent_Layer SHALL record an Audit_Event with the Tenant, the agent type and an input and output summary.
3. THE Agent_Layer SHALL pass only Secret_References and redacted values to any agent.
4. WHERE a Tenant enables an LLM provider, THE Agent_Layer SHALL invoke it through a provider abstraction with redaction applied to inputs and outputs.
5. IF the LLM provider is unavailable, THEN THE Agent_Layer SHALL fall back to the deterministic implementation.
6. THE Agent_Layer SHALL limit agent tool permissions to read, generate and validate.
7. WHEN the operations agent receives a failed Deployment_Run, THE Agent_Layer SHALL return remediation suggestions that reference the failing step.

### Requirement 11: Frontend Console

**User Story:** As a platform builder, I want a guided console, so that I can provision a data platform in a few clicks.

#### Acceptance Criteria

1. THE Frontend SHALL provide a wizard covering Tenant context, Project, Environment, provider, Components, requirements, validation, plan, approval and apply.
2. WHEN a user selects a provider, THE Frontend SHALL show only the Components and modes that the provider supports.
3. THE Frontend SHALL display the Blueprint, plan summary, policy results, cost estimate and security findings before an approval is requested.
4. WHILE a Deployment_Run is in progress, THE Frontend SHALL show status and logs and refresh them without a page reload.
5. THE Frontend SHALL render only features permitted by the signed-in user's role.
6. THE Frontend SHALL provide Tenant administration screens for users, roles, Cloud_Connections and policies.
7. THE Frontend SHALL meet WCAG 2.1 AA for the wizard, approval, monitoring and incident screens.
8. THE Frontend SHALL present build, monitor, analyze and fix capabilities in one console with a single sign-in and a single Tenant context.

### Requirement 12: Monitoring and Analysis in the DPE Console

**User Story:** As a platform operator, I want to monitor and analyze my data platforms inside DPE, so that I do not need a separate observability tool.

#### Acceptance Criteria

1. THE Observability_Module SHALL show each Platform_Resource with its provider, Environment, health status and key metrics.
2. THE Observability_Module SHALL provide views for infrastructure health, streams, pipelines and jobs, data quality, lineage, and Incidents.
3. WHEN a user opens a Platform_Resource, THE Observability_Module SHALL show its metrics, logs, traces, active Incidents and recent Deployment_Runs together.
4. WHEN a user selects a time range, THE Observability_Module SHALL apply it to every panel on the current view.
5. THE Observability_Module SHALL show an explicit "unknown" or "no data" state when DataObs has no observation, and not a healthy state.
6. WHERE a Tenant has existing infrastructure not provisioned by DPE, THE Observability_Module SHALL allow the Tenant to register it as a Platform_Resource for monitoring.
7. WHEN a user requests analysis of an Incident, THE Agent_Layer SHALL return a summary of probable causes with links to the supporting evidence.
8. THE Observability_Module SHALL show evidence for each health status, including source and observation time.
9. WHILE the Observability_Module is visible, THE Frontend SHALL refresh live data at an interval that can be set per Tenant, and pause refresh while the page is hidden.

### Requirement 13: Incident Remediation and Day-2 Operations

**User Story:** As a platform operator, I want to fix problems from the same console where I see them, so that detection and repair form one workflow.

#### Acceptance Criteria

1. WHEN DataObs raises an Incident for a Platform_Resource, THE Control_Plane SHALL record it against the Tenant and make it visible in the Frontend.
2. WHEN a user requests remediation for an Incident, THE Agent_Layer SHALL propose one or more Remediation_Actions with expected impact and risk.
3. WHEN a user selects a Remediation_Action, THE Control_Plane SHALL create a Deployment_Run that follows the plan, policy check, approval and apply sequence.
4. THE DPE_Platform SHALL prevent a Remediation_Action from executing without an approved Approval.
5. WHEN a Remediation_Action completes, THE Control_Plane SHALL link the Deployment_Run to the Incident and record an Audit_Event.
6. WHEN a Remediation_Action completes, THE Observability_Module SHALL show whether the Incident cleared after the next observation window.
7. WHERE a Tenant configures notification channels, THE Control_Plane SHALL send Incident notifications through those channels without including raw secret values.
8. THE Control_Plane SHALL support day-2 operations of scaling, configuration change, version upgrade and destroy as Blueprint changes that follow the standard deployment lifecycle.

### Requirement 14: Tenant Quotas, Usage and Cost

**User Story:** As a platform operator, I want quotas and usage records per Tenant, so that I can control consumption and support billing.

#### Acceptance Criteria

1. THE Control_Plane SHALL enforce configurable per-Tenant quotas on Projects, Environments, concurrent Deployment_Runs and agent invocations.
2. IF a Tenant exceeds a quota, THEN THE Control_Plane SHALL reject the request with a quota error that names the quota.
3. THE Control_Plane SHALL record Usage_Records for Deployment_Runs, agent invocations and managed Components.
4. WHEN a plan is produced, THE Agent_Layer SHALL attach a cost estimate to the Deployment_Run.
5. WHEN a client requests usage, THE Control_Plane SHALL return only Usage_Records of the requesting Tenant.

### Requirement 15: Deployment and Operation of DPE Itself

**User Story:** As a platform operator, I want to run DPE in production, so that I can serve multiple organizations reliably.

#### Acceptance Criteria

1. THE DPE_Platform SHALL provide container images for the Control_Plane, Frontend and Worker_Layer, tagged by semantic version and Git SHA.
2. THE DPE_Platform SHALL provide a Helm chart that deploys all components onto Kubernetes against an external PostgreSQL database.
3. THE Control_Plane SHALL expose liveness and readiness endpoints.
4. THE Control_Plane SHALL emit OpenTelemetry metrics, traces and structured logs.
5. THE Worker_Layer SHALL run each job in an isolated process or container with least-privilege credentials.
6. WHEN the Worker_Layer restarts, THE Worker_Layer SHALL resume or fail any in-flight job in a defined state recorded in the State_Store.
7. THE DPE_Platform SHALL support three Install_Modes: Kubernetes with the Helm chart, a single host with docker-compose, and a self-managed installation on virtual machines that runs each component as an operating-system service without containers.
8. THE DPE_Platform SHALL use the same configuration settings and the same database migrations in every Install_Mode.
9. THE DPE_Platform SHALL provide an install, upgrade and rollback procedure for each Install_Mode, and continuous integration SHALL smoke-test each Install_Mode.

### Requirement 16: Parallel Workstreams and Kiro Delivery Assets

**User Story:** As an engineering lead, I want separate Workstreams with dedicated Coding_Agents and shared Kiro context, so that several agents can build in parallel without conflicting.

#### Acceptance Criteria

1. THE DPE_Platform repository SHALL define these Workstreams: Control_Plane and multi-tenancy, State_Store and migrations, Worker_Layer, AWS adapter, GCP adapter, Azure adapter, Observability_Integration and Observability_Gateway, Observability_Module and Frontend, Agent_Layer, External_Platform Connectors, and Quality and Delivery.
2. THE DPE_Platform repository SHALL record, for each Workstream, the owned paths, the interfaces it exposes and the interfaces it consumes.
3. THE DPE_Platform repository SHALL provide one Coding_Agent definition per Workstream that restricts the agent to the owned paths of that Workstream.
4. THE DPE_Platform repository SHALL provide Steering_Files covering product context, architecture, multi-tenancy rules, security and secrets, testing, the Provider_Contract, DataObs integration, and the parallel delivery workflow.
5. THE DPE_Platform repository SHALL provide Skills for adding a Provider_Adapter, adding a Component type, adding a tenant-scoped API endpoint, adding a DataObs monitor, and writing a database migration.
6. THE DPE_Platform repository SHALL provide Kiro hooks that run tests on file save, run a secret scan before a commit and flag Terraform changes that omit tenant tags.
7. WHEN two Workstreams need a shared interface, THE DPE_Platform repository SHALL define it in a versioned contract document before either Workstream implements against it.
8. IF a change touches paths owned by a different Workstream, THEN THE continuous integration pipeline SHALL require review from that Workstream's code owner.
9. THE Quality and Delivery Workstream SHALL maintain a CI pipeline that runs Python tests, frontend tests, Terraform validation, Provider_Contract conformance tests, tenant isolation tests and secret scanning.

### Requirement 17: Tenant Accounts and Terraform State

**User Story:** As a tenant administrator, I want DPE to deploy into my own cloud accounts and use my own Terraform workspace or state storage, so that my infrastructure and state stay under my control.

#### Acceptance Criteria

1. THE Control_Plane SHALL accept an existing Tenant_Account for each Environment, or create one through Account_Vending. Account_Vending SHALL run only in the customer's own organization, only as a Deployment_Run with plan, approval and apply, and never from the Agent_Layer.
2. THE Control_Plane SHALL associate each Environment with exactly one Tenant_Account and one State_Backend.
3. THE DPE_Platform SHALL support the State_Backend strategies tenant-account storage, Tenant-supplied Terraform workspace and platform-managed storage.
4. WHERE the State_Backend is tenant-account storage, THE Worker_Layer SHALL store Terraform state and locks in the Tenant_Account using role-assumption or federated credentials.
5. WHERE the State_Backend is a Tenant-supplied Terraform workspace, THE Worker_Layer SHALL run plan and apply in that workspace and record the workspace identifier in the Deployment_Run.
6. WHERE the State_Backend is platform-managed storage, THE Control_Plane SHALL allow it only in local development mode and in proof-of-concept Tenants.
7. WHEN a user configures a State_Backend, THE Control_Plane SHALL verify access, locking and encryption support before marking it active.
8. IF a State_Backend cannot be reached or locked, THEN THE Worker_Layer SHALL fail the Deployment_Run before any change is made and record the reason.
9. THE Worker_Layer SHALL use credentials scoped to the Tenant_Account of the Environment and SHALL NOT use credentials of another Tenant_Account in the same job.
10. THE Control_Plane SHALL reject a Deployment_Run whose Tenant_Account is not the Tenant_Account of the target Environment.
11. THE Worker_Layer SHALL refuse to run a job when the State_Backend of the Environment is not active.

### Requirement 18: Governance and Route to Live

**User Story:** As a risk and compliance owner, I want every production change to follow a governed path with evidence, so that large organizations can adopt DPE under their change management rules.

#### Acceptance Criteria

1. THE Control_Plane SHALL support a Governance_Profile for each Environment.
2. THE Control_Plane SHALL support a Promotion_Path per Project in which each Environment is promoted from the previous Environment.
3. WHEN a Blueprint version is proposed for an Environment that has a predecessor in the Promotion_Path, THE Control_Plane SHALL require that the same Blueprint version has been applied successfully in the predecessor Environment.
4. WHEN a change to an Environment is requested, THE Control_Plane SHALL create a Change_Request that contains the Blueprint version, plan summary, policy results, cost estimate and security findings.
5. WHERE a Governance_Profile requires N approvals, THE Control_Plane SHALL permit apply only after N distinct approvers with the approver role have approved the Change_Request.
6. WHERE a Governance_Profile defines a Change_Window, THE Control_Plane SHALL reject an apply outside an allowed Change_Window.
7. WHILE an Environment has an active change freeze, THE Control_Plane SHALL reject apply requests for that Environment other than Break_Glass requests.
8. WHERE a Tenant configures an external change management system, THE Control_Plane SHALL link each Change_Request to the external ticket and SHALL require a valid ticket reference before apply.
9. WHEN a Break_Glass request is made, THE Control_Plane SHALL require a reason, an approval by a user with the admin role, and a post-change review task.
10. WHEN a Break_Glass apply completes, THE Control_Plane SHALL record an Audit_Event of type break_glass and notify the configured channels.
11. WHEN a Change_Request reaches a terminal state, THE Control_Plane SHALL store an evidence bundle containing the plan, policy results, approvals, cost estimate and run logs, and SHALL make it exportable by the Tenant.
12. THE Control_Plane SHALL detect drift between the applied Blueprint and the live Environment on a schedule set by the Governance_Profile and record a drift finding.
13. WHEN a drift finding is recorded for an Environment with a production type, THE Control_Plane SHALL create an Incident and notify the configured channels.
14. THE Control_Plane SHALL apply the default Governance_Profile of the Tenant to any Environment that lacks one, and the default profile SHALL require at least one approval for production Environments.
15. WHERE a Tenant configures the ServiceNow_Integration, THE Control_Plane SHALL require, before an apply to a production Environment, a ServiceNow change ticket that is in an approved state and whose planned start and end include the apply time.
16. WHEN the Control_Plane checks a ServiceNow change ticket, THE Control_Plane SHALL verify the ticket state, the planned window and that the ticket references the Change_Request identifier.
17. WHEN a user with the builder role requests an Implementation_Package for a Change_Request in a development or test Environment, THE Control_Plane SHALL generate it from the Blueprint diff, plan summary, implementation steps, rollback plan, lower-environment test evidence, risk summary and cost estimate.
18. WHERE the ServiceNow_Integration is configured, WHEN a user requests ticket creation for a Change_Request, THE Control_Plane SHALL create the change ticket in ServiceNow from the Implementation_Package and store the ticket reference on the Change_Request.
19. WHERE the ServiceNow_Integration is not configured, THE Control_Plane SHALL let the user download the Implementation_Package in a file format that ServiceNow can import.
20. IF the referenced ServiceNow change ticket is cancelled, closed, not approved or outside its planned window, THEN THE Control_Plane SHALL reject the apply request.
21. WHEN an apply to a production Environment completes, THE Control_Plane SHALL update the ServiceNow change ticket with the outcome and a link to the evidence bundle.

### Requirement 19: Delivery, DevOps and DevSecOps Observability

**User Story:** As a delivery lead, I want to see deployment state and errors from CI/CD, DevOps and DevSecOps in the same console, so that I can find and fix delivery problems along with runtime problems.

#### Acceptance Criteria

1. THE Observability_Module SHALL show the state of every Deployment_Run and Change_Request per Environment, including status, duration, approver, and errors.
2. WHEN a Deployment_Run fails, THE Observability_Module SHALL show the failing step and the error message with secrets redacted.
3. THE Observability_Integration SHALL ingest Delivery_Events from CI/CD systems through OpenTelemetry and signed webhooks, with adapters for GitHub Actions, GitLab CI, Jenkins and Azure DevOps.
4. THE Observability_Module SHALL show pipeline runs with status, duration, failure reason, branch and commit for each Project.
5. THE Observability_Module SHALL compute and show DORA_Metrics per Project and Environment over a selectable time range.
6. THE Observability_Integration SHALL ingest Security_Findings from static analysis, dependency, container image, infrastructure-as-code and secret scanning tools.
7. THE Observability_Module SHALL show Security_Findings by severity, Project and Environment, and the gate status that those findings produced.
8. WHEN a Delivery_Event or Deployment_Run precedes an Incident on the same Platform_Resource within a configurable correlation window, THE Observability_Module SHALL show the Delivery_Event as a possible cause.
9. WHEN a user opens a Change_Request, THE Observability_Module SHALL show the linked pipeline runs, Security_Findings and Deployment_Runs.
10. THE Observability_Gateway SHALL scope all Delivery_Events and Security_Findings to the Tenant that owns them.
11. IF no Delivery_Events exist for a Project in the selected time range, THEN THE Observability_Module SHALL show a no-data state and not zero failures.
12. IF a Delivery_Event webhook has an invalid signature, THEN THE Observability_Integration SHALL reject it and record a security Audit_Event.

### Requirement 20: Elasticsearch-native SRE Operations

**User Story:** As a site reliability engineer, I want DPE to use the full set of Elasticsearch and Kibana capabilities for alerting, anomaly detection and service objectives, so that alert noise is low and out-of-hours incidents are handled consistently.

#### Acceptance Criteria

1. THE Observability_Integration SHALL create and manage Elasticsearch/Kibana Alert_Rules, machine learning anomaly detection jobs, SLOs and Cases for each Tenant through the Observability_Gateway.
2. WHEN a user defines an SLO for a Platform_Resource, THE Observability_Module SHALL show the SLO target, the current attainment, the remaining error budget and the burn rate.
3. WHEN the burn rate of an SLO exceeds a configured threshold, THE Observability_Integration SHALL raise an alert for that SLO.
4. WHERE a Tenant enables anomaly detection for a Platform_Resource, THE Observability_Integration SHALL create anomaly detection jobs for its key metrics and surface detected anomalies in the Observability_Module.
5. THE Observability_Integration SHALL implement Alert_Zero by grouping alerts with the same fingerprint within a time window into one Incident and recording the number of grouped alerts.
6. WHILE an Environment has an approved Change_Window for planned work, THE Observability_Integration SHALL suppress alerts caused by planned work for the affected Platform_Resources and record that they were suppressed.
7. THE Observability_Module SHALL show the Alert_Zero metrics of alert volume, deduplication ratio, suppressed count and actionable alert backlog.
8. WHERE a Tenant enables Night_Shift, THE Control_Plane SHALL triage each new Incident outside the Tenant's business hours, attach the analysis from the Agent_Layer, and notify the on-call user.
9. WHERE a Tenant enables Night_Shift and a Standing_Approval covers a runbook action, THE Control_Plane SHALL execute that runbook action through the Worker_Layer within the scope and expiry of the Standing_Approval.
10. IF a runbook action is not covered by an unexpired Standing_Approval, THEN THE Control_Plane SHALL not execute it and SHALL escalate the Incident to the on-call user.
11. THE Control_Plane SHALL not accept a Standing_Approval that covers an Environment whose Governance_Profile prohibits standing approvals.
12. WHEN a Night_Shift period ends, THE Control_Plane SHALL produce a handover report listing Incidents handled, actions taken, open Incidents and pending decisions.
13. THE Control_Plane SHALL record an Audit_Event for each Night_Shift triage and runbook action.
14. THE Control_Plane SHALL support Tenant-defined on-call schedules and escalation order.
15. THE Observability_Gateway SHALL keep all Alert_Rules, anomaly detection jobs, SLOs, Cases and their results scoped to one Tenant.
16. THE Observability_Integration SHALL require Elasticsearch and Kibana version 9.6 or later for DataObs.
17. IF the connected Elasticsearch version is earlier than 9.6, THEN THE Observability_Integration SHALL report the version as unsupported and disable the SRE features that depend on 9.6.

### Requirement 21: Migration from the Current MVP

**User Story:** As a maintainer, I want the existing MVP behaviors preserved during the transition, so that current users and tests do not break.

#### Acceptance Criteria

1. THE Control_Plane SHALL keep the existing `/projects`, `/blueprints/validate`, `/policies/evaluate`, `/audit/events` and `/deployments` endpoints functional for a default Tenant until a documented deprecation date.
2. WHERE no Tenant is configured, THE Control_Plane SHALL operate with a single default Tenant.
3. THE DPE_Platform SHALL keep the plan, approve, apply sequence enforced in every mode.
4. THE DPE_Platform SHALL keep the existing automated tests passing, updated only where a requirement in this document changes the expected behavior.
5. THE DPE_Platform SHALL keep the YAML-driven `dpe` command-line deploy path working against the same Provider_Adapters as the Control_Plane.

### Requirement 22: External Platform Connectors and Access Requests

**User Story:** As a data user in a Tenant, I want to request access to an existing platform such as Snowflake through DPE, so that once the request is approved my Tenant can read or write data there without manual setup.

#### Acceptance Criteria

1. THE DPE_Platform SHALL define a Connector_Contract and a registry of Connectors keyed by External_Platform identifier.
2. THE DPE_Platform SHALL provide a Snowflake Connector in the first release.
3. WHEN a user with the builder role submits an Access_Request, THE Control_Plane SHALL record the External_Platform, Access_Mode, Access_Scope, justification, requested duration and requesting user.
4. WHEN an Access_Request is submitted, THE Policy_Engine SHALL evaluate it and attach the results to the Access_Request.
5. THE Control_Plane SHALL require approval of an Access_Request by a user with the approver role in the Tenant before any Access_Grant is created.
6. WHERE an External_Platform entry defines a data owner, THE Control_Plane SHALL also require approval by that data owner.
7. WHEN an Access_Request is approved, THE Control_Plane SHALL create the Access_Grant through the Connector as a governed job that records an Audit_Event.
8. THE Connector SHALL create an Access_Grant that is limited to the approved Access_Mode and Access_Scope and no wider.
9. WHEN an Access_Grant expires or is revoked, THE Connector SHALL remove the permissions it created and THE Control_Plane SHALL record an Audit_Event.
10. THE Control_Plane SHALL store External_Platform credentials only as Secret_References and SHALL support key-pair or OAuth authentication for Snowflake.
11. WHEN an Access_Grant is active, THE Control_Plane SHALL register the External_Platform connection as a Platform_Resource of the Tenant so that it is monitored by the Observability_Module.
12. THE Connector SHALL be usable only by the Tenant that owns the Access_Grant.
13. IF an Access_Request is rejected, THEN THE Control_Plane SHALL notify the requesting user with the reason and SHALL NOT create any permission.
14. WHERE a Tenant defines an access review period, THE Control_Plane SHALL create review tasks for each active Access_Grant at that interval and revoke grants whose review is not completed within the configured grace period.
15. THE Control_Plane SHALL allow a write Access_Mode for production External_Platform environments only when the Governance_Profile for the Tenant permits it.
16. THE Observability_Integration SHALL ingest usage and query telemetry from each connected External_Platform, such as Snowflake account usage views, scoped to the Tenant's Access_Grants.
17. WHERE a Connector is packaged as a Connector_Plugin, THE Control_Plane SHALL install it only if its manifest is valid and its signature verifies against a trusted key.
18. IF a Connector_Plugin manifest declares capabilities or permissions that the Connector_Contract does not allow, THEN THE Control_Plane SHALL reject the plugin.
19. THE Frontend SHALL provide a catalog of available Connectors and a guided Access_Request flow showing request status, approvers, and active Access_Grants.
20. THE DPE_Platform SHALL allow Connectors for further External_Platforms to be added through registration, without changes to the Control_Plane or Frontend.

### Requirement 23: Licensing and Ownership

**User Story:** As the owner of the product, I want DPE licensed and labeled as KJC InfoTech software, consistent with DataObs, so that ownership is clear to customers and contributors.

#### Acceptance Criteria

1. THE DPE_Platform repository SHALL contain a LICENSE file stating that DPE is proprietary software owned by KJC InfoTech Limited and that no license to use, copy, modify or distribute it is granted without prior written permission.
2. THE DPE_Platform repository SHALL contain NOTICE and THIRD_PARTY_LICENSES files that list the third-party components used and their licenses.
3. THE DPE_Platform repository SHALL declare the license and copyright owner in the Python and frontend package metadata.
4. THE DPE_Platform repository SHALL describe the license and ownership in the README and SHALL record the license change in the CHANGELOG.
5. THE continuous integration pipeline SHALL fail a build that introduces a dependency whose license is not on an approved list.
6. THE Frontend and API documentation SHALL display the KJC InfoTech copyright notice.
7. THE DPE_Platform SHALL include the copyright notice in generated Implementation_Packages, evidence bundles and handover reports.

### Requirement 24: User Interface Experience and KJC InfoTech Branding

**User Story:** As a user and as the product owner, I want a polished, consistent, branded console, so that DPE looks and feels like a premium enterprise product.

#### Acceptance Criteria

1. THE Frontend SHALL implement a Design_System with shared tokens for color, typography, spacing, elevation and motion, and reusable components built on those tokens.
2. THE Frontend SHALL display the KJC InfoTech logo and product name in the header, sign-in screen, about dialog and footer in line with the Branding_Standard.
3. THE Frontend SHALL provide light and dark themes and SHALL remember the user's selection.
4. THE Frontend SHALL be responsive from tablet width to wide desktop width.
5. THE Frontend SHALL provide, for every data view, designed loading, empty, error and no-data states.
6. THE Frontend SHALL visualize a Blueprint as an interactive topology diagram showing Components, dependencies and health.
7. THE Frontend SHALL provide a command palette for navigation and common actions.
8. WHERE the user has requested reduced motion, THE Frontend SHALL disable non-essential animation.
9. THE Frontend SHALL meet WCAG 2.1 AA contrast for both themes.
10. THE Frontend SHALL show the KJC InfoTech identity in exported documents, browser tab title and favicon.
11. THE Frontend SHALL reach first meaningful paint within 2 seconds on a reference desktop profile for the console home page.
12. THE Frontend SHALL support Tenant-level display of the Tenant name and logo alongside the KJC InfoTech branding.
13. THE DPE_Platform SHALL keep the KJC InfoTech branding assets in one versioned location so that all surfaces use the same assets.

### Requirement 25: Admin Console and DPE Self-Observability

**User Story:** As a platform or Tenant administrator, I want one admin page for configuration and for monitoring DPE itself, so that I can run DPE without going to other tools.

#### Acceptance Criteria

1. THE Frontend SHALL provide an Admin_Console reachable only by users with an administration permission.
2. THE Admin_Console SHALL let a Tenant administrator manage users, Roles, Role_Grants, role mappings, realms, the MFA policy, Cloud_Connections, State_Backends, Governance_Profiles, notification channels and integrations of that Tenant.
3. THE Admin_Console SHALL let a platform administrator manage Tenants, platform realms, platform operators, cross-tenant Roles, the Observability_Backend connection and license status.
4. THE DPE_Platform SHALL send its own metrics, logs and traces (API, worker, queue, database and Observability_Backend connection) through OpenTelemetry to a platform index pattern `dpe-platform-*` that is separate from every Tenant index.
5. THE Admin_Console SHALL show, for platform administrators, DPE health: API latency and error rate, queue depth and age, worker status, failed jobs, database health, migration version, signing-key age, license expiry and Observability_Backend status.
6. THE Admin_Console SHALL show a Tenant administrator only the usage, jobs and audit events of that Tenant, never platform telemetry of other Tenants.
7. WHEN a DPE health indicator crosses its threshold, THE DPE_Platform SHALL raise a platform alert to the platform notification channels.

### Requirement 26: Tenant Onboarding

**User Story:** As a new Tenant administrator, I want a guided onboarding, so that I can go from no setup to a working data platform in one flow.

#### Acceptance Criteria

1. THE Frontend SHALL provide an onboarding wizard that asks whether the Tenant already has a Tenant_Account.
2. WHEN the Tenant has a Tenant_Account, THE wizard SHALL create a Cloud_Connection through role assumption and verify it with a read-only check.
3. WHEN the Tenant has no Tenant_Account, THE wizard SHALL create an Account_Vending Change_Request in the customer's management account, which runs only after plan and approval.
4. THE wizard SHALL ask for the Routable_VPC CIDR, validate that it is a private range of size /16 to /24 that does not overlap the Isolated_VPC CIDR, and accept an optional Isolated_VPC CIDR from the shared address space `100.64.0.0/10`.
5. THE wizard SHALL list the services of the Capability_Catalog for the selected cloud and let the user select any subset.
6. WHEN the user selects no services, THE wizard SHALL select the Baseline_Platform.
7. THE wizard SHALL produce a Blueprint and a plan, show cost and policy results, and submit the plan for approval. THE wizard SHALL NOT apply.
8. THE wizard SHALL let the user save progress and resume later.

### Requirement 27: Secure Network Model

**User Story:** As a security owner, I want all provisioned infrastructure in a network that cannot be reached from outside, so that the data platform has the smallest possible exposure.

#### Acceptance Criteria

1. THE Provider_Adapter SHALL place every data, compute and service endpoint in the Isolated_VPC and SHALL place only load balancers, private NAT gateways and transit or peering attachments in the Routable_VPC.
2. THE Isolated_VPC SHALL have no internet gateway and no route to an internet gateway.
3. THE Provider_Adapter SHALL reach cloud services from the Isolated_VPC through private endpoints (for AWS, VPC gateway and interface endpoints) and SHALL reach the customer network only through the Routable_VPC.
4. THE Provider_Adapter SHALL create security rules that deny by default and allow only the ports each selected service needs, between the subnets that need them.
5. THE Provider_Adapter SHALL encrypt data at rest with customer-managed keys and data in transit with TLS for every service that supports it.
6. THE Provider_Adapter SHALL enable network flow logs for both networks and send them to the Tenant's observability indices.
7. THE Policy_Engine SHALL block a Blueprint that places a resource with a public address or a public endpoint in either network unless a Governance_Profile exception allows it.

### Requirement 28: Capability Catalog Across Clouds

**User Story:** As a platform builder, I want to pick capabilities and get each cloud's native service, so that the same choices work on AWS, Azure, GCP, IBM Cloud, Oracle Cloud and VMware.

#### Acceptance Criteria

1. THE DPE_Platform SHALL define a Capability_Catalog in which each capability maps to one native service per provider, or is marked unavailable for that provider.
2. THE Capability_Catalog for AWS SHALL cover at least Amazon S3, Amazon MSK, Amazon EMR Serverless, Amazon RDS, Amazon OpenSearch Service, Amazon Bedrock, Amazon SageMaker, Amazon Athena, AWS Glue, Amazon EKS and Amazon ECS.
3. THE Capability_Catalog SHALL map the same capabilities to Azure, GCP, IBM Cloud, Oracle Cloud Infrastructure and VMware equivalents, and SHALL mark a mapping as preview until its Provider_Adapter is validated on a real account.
4. THE Provider_Adapter SHALL declare the catalog entries it implements, and THE Frontend SHALL show only those entries as selectable.
5. THE Baseline_Platform SHALL resolve per provider through the Capability_Catalog.

### Requirement 29: Telemetry Configuration for Provisioned Services

**User Story:** As an SRE, I want every platform DPE builds to ship its telemetry to Elasticsearch automatically, so that monitoring works from the first apply.

#### Acceptance Criteria

1. WHEN a Blueprint is planned, THE Observability_Integration SHALL generate a Telemetry_Profile for every selected service and include it in the same plan.
2. THE Telemetry_Profile SHALL use the cloud's native export path for metrics and logs (for AWS, CloudWatch metric streams and log subscriptions through Amazon Data Firehose or the Elastic AWS integration) and an OpenTelemetry collector for hosts, containers and application traces.
3. THE Telemetry_Profile SHALL send data only to the Tenant's indices (`dataobs-{tenant}-*`) and only over private connectivity from the Isolated_VPC.
4. THE Observability_Integration SHALL install, for each selected service, default dashboards, Alert_Rules and SLO templates in the Tenant's Kibana space.
5. THE Telemetry_Profile SHALL reference credentials for the Observability_Backend only as Secret_References.
6. THE Observability_Module SHALL show, for each Platform_Resource, whether telemetry is arriving and when it last arrived.

### Requirement 30: Marketplace Extension Point

**User Story:** As the product owner, I want a place to add marketplace products later, so that the basic platform does not need to change when products are added.

#### Acceptance Criteria

1. THE DPE_Platform SHALL define a Marketplace_Product manifest that declares the product's capabilities, required permissions, Blueprint fragments and telemetry needs.
2. THE Control_Plane SHALL install a Marketplace_Product only when its manifest is valid and its signature verifies against a trusted key.
3. THE Control_Plane SHALL install Marketplace_Products through plan, approval and apply like any other change.
4. THE first release of the marketplace SHALL provide the manifest format, validation and registry only, without products or a marketplace user interface.
