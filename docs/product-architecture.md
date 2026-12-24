# DPE Product Architecture

> **Note.** This page is the earlier product plan and is kept for history. It is **superseded** by the [architecture reference](architecture/overview.md), [components](architecture/components.md) and [known differences from the spec](architecture/known-differences-from-spec.md). Where the two disagree, the architecture reference describes the code.

DPE is evolving from an infrastructure framework into a self-managed product that lets teams design, validate, plan, and deploy complete data platforms with a few clicks. The product direction is to combine a guided frontend experience with a robust backend control plane, asynchronous execution workers, and interactive agents that help users make safe, auditable platform decisions.

## Current state

DPE currently provides:

- Terraform modules for cloud infrastructure provisioning.
- Ansible, Puppet, and shell-based configuration options.
- YAML-driven deployment workflows.
- A refactored Python deployment engine under `src/dpe/`.
- An MVP backend API under `src/dpe_api/`.
- A secret reference model for safer configuration handling.
- A stabilized CI and test foundation.

DPE does **not yet** implement a full frontend experience or a dedicated agent orchestration layer.

## Target architecture

The target product architecture is built around six cooperating layers.

### 1) Frontend layer

The frontend is the self-service UI used by platform builders and operators.

- Guided platform builder wizard.
- Project and environment management.
- Blueprint visualization.
- Plan/apply approval screen.
- Deployment status and log views.
- Agent chat/assistant panel.

### 2) Backend API control plane

The control plane is the product system-of-record and orchestration entrypoint.

- Projects.
- Environments.
- Blueprints.
- Deployment runs.
- Validation requests.
- Plan/apply requests.
- Logs and status APIs.
- Future authentication and RBAC.

### 3) Agent orchestration layer

The agent layer provides guided assistance and automates analysis tasks while preserving human approval boundaries.

- Requirement discovery.
- Architecture recommendation.
- Cost estimation.
- Security/compliance review.
- IaC/config generation.
- Validation and troubleshooting.
- Day-2 operations support.

### 4) Worker/execution layer

The worker layer runs all heavy and long-lived infrastructure/configuration jobs asynchronously.

- Terraform `init` / `validate` / `plan` / `apply`.
- Ansible/Puppet/shell execution.
- Job queue processing.
- Structured log capture.
- Cancellation and retry support.
- Safe separation from synchronous API request lifecycle.

### 5) State and audit layer

The state and audit layer stores operational truth and governance history.

- Projects.
- Blueprints.
- Deployment runs.
- Agent tasks.
- Approvals.
- Generated artifacts.
- Audit events.
- Logs.

### 6) Secrets boundary

The secrets model remains strict across all layers.

- Secret references only.
- No raw secret values in prompts, logs, or API responses.
- Future integrations: AWS Secrets Manager, GCP Secret Manager, Azure Key Vault.
- `value_from_env` support for local development.

## Core domain model

### Workspace

- **Purpose:** Top-level container for related platform initiatives.
- **Key fields:** `id`, `name`, `description`, `owner`, `created_at`, `updated_at`.
- **Relationships:** Has many `Project` objects.

### Project

- **Purpose:** Logical product/platform unit managed by users.
- **Key fields:** `id`, `workspace_id`, `name`, `cloud_provider`, `labels`, `created_at`.
- **Relationships:** Belongs to one `Workspace`; has many `Environment`, `Blueprint`, and `DeploymentRun` objects.

### Environment

- **Purpose:** Execution context (e.g., dev/stage/prod) for a project.
- **Key fields:** `id`, `project_id`, `name`, `type`, `region`, `policy_profile`, `created_at`.
- **Relationships:** Belongs to one `Project`; has many `Blueprint` versions and `DeploymentRun` records.

### Blueprint

- **Purpose:** Versioned desired-state definition for a target data platform.
- **Key fields:** `id`, `project_id`, `environment_id`, `version`, `components`, `constraints`, `status`.
- **Relationships:** Belongs to `Project` and `Environment`; contains many `Component`; generates many `GeneratedArtifact`; can trigger many `DeploymentRun`.

### Component

- **Purpose:** A deployable platform capability (e.g., Kafka, RDBMS, search, object storage, Spark, observability).
- **Key fields:** `id`, `blueprint_id`, `type`, `provider`, `settings`, `dependencies`.
- **Relationships:** Belongs to one `Blueprint`; influences generated IaC/config artifacts.

### DeploymentRun

- **Purpose:** Immutable record of each validate/plan/apply execution lifecycle.
- **Key fields:** `id`, `project_id`, `environment_id`, `blueprint_id`, `action`, `status`, `started_at`, `ended_at`.
- **Relationships:** Belongs to `Project`, `Environment`, and `Blueprint`; has many `Approval`, `AuditEvent`, and log records.

### AgentTask

- **Purpose:** Tracks an individual agent operation and its outputs.
- **Key fields:** `id`, `project_id`, `environment_id`, `agent_type`, `input_summary`, `output_summary`, `status`, `created_at`.
- **Relationships:** Can reference a `Blueprint`, produce `GeneratedArtifact`, and emits `AuditEvent`.

### Approval

- **Purpose:** Captures explicit user approval decisions for controlled transitions.
- **Key fields:** `id`, `deployment_run_id`, `approval_type`, `decision`, `approver`, `comment`, `decided_at`.
- **Relationships:** Belongs to `DeploymentRun`; referenced by `AuditEvent`.

### CredentialReference

- **Purpose:** Canonical pointer to secret material without exposing values.
- **Key fields:** `id`, `scope`, `provider`, `reference`, `value_from_env`, `created_at`.
- **Relationships:** Referenced by `Project`, `Environment`, `Blueprint`, and runtime worker contexts.

### AuditEvent

- **Purpose:** Append-only governance trail of user, system, and agent actions.
- **Key fields:** `id`, `actor_type`, `actor_id`, `action`, `resource_type`, `resource_id`, `timestamp`, `metadata`.
- **Relationships:** Can be linked to `DeploymentRun`, `AgentTask`, `Approval`, and `GeneratedArtifact`.

### GeneratedArtifact

- **Purpose:** Stores machine-generated outputs for review and reuse.
- **Key fields:** `id`, `source_type`, `source_id`, `artifact_type`, `path_or_uri`, `checksum`, `created_at`.
- **Relationships:** Produced by `AgentTask` or deployment preparation; consumed by `DeploymentRun`; referenced by `AuditEvent`.

## Mermaid diagrams

### Diagram 1: Control plane architecture

```mermaid
flowchart LR
    U[User] --> FE[Frontend Layer\nWizard + Builder + Logs + Agent Chat]
    FE --> API[Backend API Control Plane\nProjects/Environments/Blueprints/Runs]

    API --> AG[Agent Orchestration Layer\nRequirement/Architecture/Security/Cost/Ops Agents]
    API --> W[Worker/Execution Layer\nTerraform + Ansible/Puppet/Shell]

    AG --> API
    W --> API

    API --> S[(State & Audit Layer\nProjects/Blueprints/Runs/Approvals/Artifacts/Audit/Logs)]
    AG --> S
    W --> S

    SB[Secrets Boundary\nReferences Only] --- API
    SB --- AG
    SB --- W
```

### Diagram 2: Deployment lifecycle

```mermaid
flowchart LR
    A[User requirements] --> B[Requirement Agent questions]
    B --> C[Blueprint proposal]
    C --> D[Validation]
    D --> E[Terraform plan]
    E --> F[User approval]
    F --> G[Terraform apply]
    G --> H[Status and logs]
    H --> I[Day-2 operations support]

    C --> J[Security Agent review]
    C --> K[Cost Agent estimate]
    J --> F
    K --> F
```

## First product journey

1. User creates a project and environment.
2. User selects the cloud provider.
3. User selects data platform components.
4. Requirement Agent asks sizing, security, and compliance questions.
5. Architecture Agent proposes a blueprint.
6. Security Agent reviews risky settings.
7. Cost Agent estimates expected spend.
8. User approves the blueprint.
9. DPE generates configuration and IaC artifacts.
10. DPE runs validation and Terraform plan.
11. User approves apply.
12. Worker executes deployment.
13. User tracks deployment logs and status.
14. Ops Agent assists with failure remediation and day-2 operations.

## MVP scope

- Single-user local/self-managed deployment.
- In-memory or simple local store initially.
- Project creation.
- Blueprint validation.
- Plan/apply job creation.
- Log/status retrieval.
- Basic frontend wizard.
- Mocked or simple agent workflows initially.
- Environment-variable secret resolution for local use.

## Non-goals for MVP

- Multi-tenant SaaS.
- Full RBAC.
- Billing/subscriptions.
- Production-grade secret manager resolution.
- Complex approval workflows.
- Full marketplace.
- Full drift remediation automation.
- Direct autonomous apply by agents.

## Phased roadmap

### Phase 0: Engine foundation (already mostly done)

- Refactor deploy engine.
- Secret model.
- CI.
- API MVP.

### Phase 1: Product control plane MVP

- Persistent store.
- API hardening.
- Job queue.
- Plan/apply approvals.
- Better logs.
- Deployment artifact storage.

### Phase 2: Frontend MVP

- Guided wizard.
- Blueprint visualization.
- Plan/apply screens.
- Deployment status and logs.

### Phase 3: Agent-assisted design

- Requirement Agent.
- Architecture Agent.
- Security Agent.
- Cost Agent.
- IaC Agent.
- Validation Agent.
- Ops Agent.

### Phase 4: Production hardening

- Auth/RBAC.
- Secret manager integrations.
- Audit trail.
- Policy-as-code.
- Persistent database.
- Worker isolation.
- Kubernetes deployment.

### Phase 5: Marketplace and enterprise features

- Blueprint marketplace.
- Cost comparison.
- Multi-cloud templates.
- Compliance packs.
- Drift detection/remediation.
- Day-2 operations automation.

## Security and governance

- Agents cannot apply infrastructure without explicit user approval.
- Agents cannot access raw secrets.
- Every agent action should create an audit event.
- All generated IaC/config artifacts should be previewed before apply.
- Plan and apply are separate operations.
- Apply requires approval in production mode.
