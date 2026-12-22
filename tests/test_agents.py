from dpe.config import validate_config
from dpe_agents.ops import OpsAgent
from dpe_agents.orchestrator import AgentOrchestrator
from dpe_agents.models import RequirementInput


def test_design_workflow_aws_blueprint_and_validation():
    orchestrator = AgentOrchestrator()
    requirement = RequirementInput(
        use_case="stream analytics",
        cloud_provider="aws",
        environment_type="production",
        expected_data_volume_gb_per_day=120,
        retention_days=90,
        availability_target="99.9%",
        budget_preference="balanced",
        compliance_requirements=["SOC2"],
        preferred_components=["kafka", "rdbms", "object_storage"],
    )

    result = orchestrator.run_design_workflow(requirement)

    assert result.blueprint.cloud_provider == "aws"
    assert result.blueprint.components
    assert result.validation_result["valid"] is True
    validate_config(result.generated_config)
    assert result.generated_config["aws"]["rdbms_password"].get("value_from_env") == "DPE_RDBMS_PASSWORD"
    assert "value" not in result.generated_config["aws"]["rdbms_password"]
    assert result.approval_requirement.required is True
    assert any("approval" in finding.message.lower() for finding in result.security_findings)
    assert len(result.audit_actions) == 6


def test_workflow_does_not_include_apply_or_terraform_actions():
    orchestrator = AgentOrchestrator()
    requirement = RequirementInput(
        use_case="warehouse",
        cloud_provider="aws",
        environment_type="dev",
        preferred_components=["rdbms"],
    )

    result = orchestrator.run_design_workflow(requirement)
    audit_text = " ".join(
        action.action.lower() + " " + action.output_summary.lower() for action in result.audit_actions
    )
    assert "deploy" not in audit_text
    assert "apply" not in audit_text
    assert "terraform" not in audit_text


def test_ops_agent_returns_remediation_text():
    agent = OpsAgent()
    response = agent.run({"error": "Permission denied", "logs": "AccessDenied and timeout while reaching endpoint"})
    suggestions = response.result["suggestions"]
    assert any("permission" in suggestion.lower() for suggestion in suggestions)
    assert any("network" in suggestion.lower() or "reachability" in suggestion.lower() for suggestion in suggestions)
