from pathlib import Path
from typing import Any

from .config import load_config, validate_config
from .config_management import run_configuration_management
from .terraform import (
    prepare_working_dir,
    terraform_apply,
    terraform_init,
    terraform_output,
    terraform_plan,
    terraform_validate,
    write_tfvars_file,
)
from .tfvars import build_tfvars


def deploy(config_path: str, working_dir: str = "deploy_workdir", plan_only: bool = False) -> dict[str, Any]:
    repo_root = str(Path(__file__).resolve().parents[2])
    config = validate_config(load_config(config_path))
    provider = config["cloud_provider"]
    tfvars = build_tfvars(config, provider)
    tf_dir = prepare_working_dir(provider, working_dir, repo_root)
    tfvars_path = write_tfvars_file(tfvars, tf_dir)
    print(f"[DPE] Generated Terraform variables file at {tfvars_path}")

    terraform_init(tf_dir)
    terraform_validate(tf_dir)
    terraform_plan(tf_dir)

    result: dict[str, Any] = {"provider": provider, "tf_dir": tf_dir, "plan_only": plan_only, "outputs": {}, "status": "planned"}
    if plan_only:
        print("[DPE] Plan-only mode enabled; skipping terraform apply and configuration management.")
        return result

    terraform_apply(tf_dir, auto_approve=True)
    try:
        outputs = terraform_output(tf_dir)
    except Exception:
        outputs = {}
    run_configuration_management(config.get("configuration_management", "ansible"), tfvars, repo_root)
    result["outputs"] = outputs
    result["status"] = "applied"
    print("[DPE] Deployment complete. Outputs:")
    import json
    print(json.dumps(outputs, indent=2))
    return result
