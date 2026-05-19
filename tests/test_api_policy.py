from dpe_api.policy import PolicySeverity, evaluate_deployment_policy


def test_value_from_env_secret_allowed() -> None:
    cfg = {"environment_type": "dev", "cloud_provider": "aws", "data_platforms": {"db": {"rdbms_password": {"value_from_env": "DPE_RDBMS_PASSWORD"}}}}
    result = evaluate_deployment_policy(cfg, action="plan")
    assert result.allowed is True


def test_plaintext_secret_blocking() -> None:
    cfg = {"data_platforms": {"db": {"api_token": "plaintext"}}}
    result = evaluate_deployment_policy(cfg)
    assert any(f.code == "PLAINTEXT_SECRET" and f.severity == PolicySeverity.blocking for f in result.findings)


def test_prod_observability_required() -> None:
    cfg = {"environment_type": "production", "cloud_provider": "aws", "data_platforms": {}}
    result = evaluate_deployment_policy(cfg)
    assert any(f.code == "PROD_OBSERVABILITY_REQUIRED" for f in result.findings)


def test_prod_placeholder_networking_blocking() -> None:
    cfg = {"environment_type": "prod", "cloud_provider": "aws", "aws": {"vpc_id": "vpc-placeholder", "subnet_a": "subnet-placeholder-a", "sg_id": "sg-placeholder"}, "data_platforms": {}}
    result = evaluate_deployment_policy(cfg)
    assert any(f.code == "PLACEHOLDER_NETWORKING" and f.severity == PolicySeverity.blocking for f in result.findings)


def test_dev_placeholder_networking_warning_with_remediation() -> None:
    cfg = {"environment_type": "dev", "cloud_provider": "aws", "aws": {"vpc_id": "vpc-placeholder"}, "data_platforms": {}}
    result = evaluate_deployment_policy(cfg)
    finding = next(f for f in result.findings if f.code == "PLACEHOLDER_NETWORKING")
    assert finding.severity == PolicySeverity.warning
    assert finding.remediation
