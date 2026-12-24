# DPE Agent Architecture

> **Note.** This page describes the first agent layer. It is kept for history and partly **superseded**: see [components](architecture/components.md#srcdpe_agents-agents), [security](architecture/security.md#agents-never-apply) and the [agent protocol](contracts/agent-protocol.md). The deterministic-agent goals below still hold.

## Goals
- Guide users from requirement intake to proposed platform blueprint and generated DPE config.
- Provide deterministic, auditable actions for a stable MVP foundation.
- Keep generated outputs previewable and safe before any deployment actions.

## Non-goals
- No Terraform apply execution.
- No cloud API mutations.
- No direct integration with live LLM providers in this MVP.

## Agent roles
- **Requirement Agent**: normalizes inputs, identifies missing fields, suggests follow-up questions.
- **Architecture Agent**: maps requirements to DPE component blueprint.
- **Cost Agent**: computes deterministic T-shirt cost estimate and cost drivers.
- **Security Agent**: flags compliance/approval/observability/network risks.
- **IaC Agent**: generates DPE config using secret references.
- **Validation Agent**: validates generated config via `dpe.config.validate_config`.
- **Ops Agent**: provides deterministic remediation suggestions from failures.

## Workflow lifecycle
1. Intake `RequirementInput`.
2. Normalize with Requirement Agent.
3. Generate blueprint with Architecture Agent.
4. Review risks with Security Agent.
5. Estimate cost with Cost Agent.
6. Generate config with IaC Agent.
7. Validate config with Validation Agent.
8. Return consolidated workflow result and audit trail.

## Approval model
- Agents may propose designs.
- Agents may generate config.
- Agents may validate config.
- Agents may explain failures.
- Agents must not apply infrastructure.
- User/policy approval is required before deployment apply.

## Secret handling
- Agents must not receive or output raw secrets.
- Local development can use `value_from_env` placeholders.
- Future integrations can use `secret_ref` for managed secret stores.
- Audit messages should avoid raw secret content and only record summaries.

## Audit model
- Every orchestrated agent call emits an `AgentAction` event.
- Events include action metadata, timestamps, and approval flags.
- Audit log is in-memory for MVP and returned with workflow result.

## Tool permissions
- Requirement/Architecture/Cost/Security/IaC/Validation/Ops agents: read/generate/validate only.
- No apply permission in MVP.

## Deterministic MVP implementation
- All agent logic is rule-based and deterministic.
- No network calls, cloud credentials, Terraform execution, or API keys required.
- Tests run fully offline in CI.

## Future LLM integration
- Introduce provider abstraction and strict prompt/tool versioning in-repo.
- Keep deterministic fallback path for testing and policy enforcement.
- Add redaction middleware and policy checks around any model invocation.
