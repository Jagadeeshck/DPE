"""High-level DPE deployment orchestration."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import load_config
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
from .platform_bridge import cli_render_context, local_state_backend, render_cli_tfvars, write_backend_file


def deploy(config_path: str, working_dir: str = "deploy_workdir", plan_only: bool = False) -> dict[str, Any]:
    """Deploy a DPE data platform from a config file."""

    repo_root = Path(__file__).resolve().parents[2]
    config = load_config(config_path)
    provider = config["cloud_provider"]
    tfvars = render_cli_tfvars(config, provider)

    tf_dir = prepare_working_dir(provider, working_dir, repo_root)
    tfvars_path = write_tfvars_file(tfvars, tf_dir)
    print(f"[DPE] Generated Terraform variables file at {tfvars_path}")

    ctx = cli_render_context(config, provider)
    backend = local_state_backend(tf_dir)
    backend_path = write_backend_file(backend.init_config(ctx), tf_dir)
    print(f"[DPE] Local development state backend written to {backend_path}")
    lock = backend.acquire_lock(ctx)
    try:
        terraform_init(tf_dir)
        terraform_validate(tf_dir)
        terraform_plan(tf_dir)

        result: dict[str, Any] = {
            "provider": provider,
            "tf_dir": tf_dir,
            "tfvars_path": tfvars_path,
            "plan_only": plan_only,
            "outputs": {},
            "status": "planned" if plan_only else "applied",
        }

        if plan_only:
            print("[DPE] Plan-only mode complete. Terraform apply and configuration management were skipped.")
            return result

        terraform_apply(tf_dir, auto_approve=True)

        try:
            outputs = terraform_output(tf_dir)
        except Exception:
            outputs = {}
        result["outputs"] = outputs

        config_tool = config["configuration_management"].lower()
        run_configuration_management(config_tool, tfvars, repo_root)

        print("[DPE] Deployment complete. Outputs:")
        print(json.dumps(outputs, indent=2))
        return result
    finally:
        backend.release_lock(lock)
