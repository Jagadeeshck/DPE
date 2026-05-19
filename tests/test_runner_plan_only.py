from __future__ import annotations

import json

from dpe import runner


def test_deploy_plan_only_skips_apply_and_configuration_management(tmp_path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "cloud_provider": "aws",
                "data_platforms": {"kafka": True},
                "configuration_management": "scripts",
                "aws": {"region": "us-east-1", "vpc_id": "vpc-123", "rdbms_password": {"value_from_env": "DPE_RDBMS_PASSWORD"}},
            }
        ),
        encoding="utf-8",
    )

    calls: list[str] = []
    monkeypatch.setenv("DPE_RDBMS_PASSWORD", "localdevsecret")

    monkeypatch.setattr(runner, "prepare_working_dir", lambda provider, working_dir, repo_root: str(tmp_path / provider))
    monkeypatch.setattr(runner, "write_tfvars_file", lambda tfvars, tf_dir: str(tmp_path / "terraform.auto.tfvars.json"))
    monkeypatch.setattr(runner, "terraform_init", lambda tf_dir: calls.append("init"))
    monkeypatch.setattr(runner, "terraform_validate", lambda tf_dir: calls.append("validate"))
    monkeypatch.setattr(runner, "terraform_plan", lambda tf_dir: calls.append("plan"))
    monkeypatch.setattr(runner, "terraform_apply", lambda *args, **kwargs: calls.append("apply"))
    monkeypatch.setattr(runner, "run_configuration_management", lambda *args, **kwargs: calls.append("config_management"))

    result = runner.deploy(str(config_path), working_dir=str(tmp_path / "work"), plan_only=True)

    assert calls == ["init", "validate", "plan"]
    assert result["provider"] == "aws"
    assert result["plan_only"] is True
    assert result["status"] == "planned"
