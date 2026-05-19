"""Terraform working directory and command helpers."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .commands import run_cmd


def prepare_working_dir(provider: str, working_dir: str | Path, repo_root: str | Path) -> str:
    """Create a provider-specific Terraform working directory."""

    repo_root_path = Path(repo_root)
    working_dir_path = Path(working_dir)
    provider_src = repo_root_path / "terraform" / provider
    provider_dst = working_dir_path / provider

    working_dir_path.mkdir(parents=True, exist_ok=True)
    if not provider_dst.is_dir():
        shutil.copytree(provider_src, provider_dst)
    return str(provider_dst)


def write_tfvars_file(tfvars: dict[str, Any], dest_dir: str | Path) -> str:
    """Write variables to a Terraform tfvars JSON file and return its path."""

    path = Path(dest_dir) / "terraform.auto.tfvars.json"
    path.write_text(json.dumps(tfvars, indent=2), encoding="utf-8")
    return str(path)


def terraform_init(tf_dir: str | Path) -> int:
    return run_cmd(["terraform", "init", "-input=false"], cwd=str(tf_dir))


def terraform_validate(tf_dir: str | Path) -> int:
    return run_cmd(["terraform", "validate"], cwd=str(tf_dir))


def terraform_plan(tf_dir: str | Path) -> int:
    return run_cmd(["terraform", "plan", "-input=false"], cwd=str(tf_dir))


def terraform_apply(tf_dir: str | Path, auto_approve: bool = True) -> int:
    cmd = ["terraform", "apply", "-input=false"]
    if auto_approve:
        cmd.insert(2, "-auto-approve")
    return run_cmd(cmd, cwd=str(tf_dir))


def terraform_output(tf_dir: str | Path) -> dict[str, Any]:
    output_json = subprocess.check_output(["terraform", "output", "-json"], cwd=str(tf_dir))
    return json.loads(output_json)


def terraform_plan_only(tf_dir: str | Path) -> None:
    """Run Terraform init, validate, and plan without applying changes."""

    terraform_init(tf_dir)
    terraform_validate(tf_dir)
    terraform_plan(tf_dir)
