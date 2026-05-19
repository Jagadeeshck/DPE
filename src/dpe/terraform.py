import json
import shutil
from pathlib import Path
from typing import Any

from .commands import run_cmd


def prepare_working_dir(provider: str, working_dir: str, repo_root: str) -> str:
    work = Path(working_dir)
    work.mkdir(parents=True, exist_ok=True)
    provider_src = Path(repo_root) / "terraform" / provider
    provider_dst = work / provider
    if not provider_dst.exists():
        shutil.copytree(provider_src, provider_dst)
    return str(provider_dst)


def write_tfvars_file(tfvars: dict[str, Any], dest_dir: str) -> str:
    path = Path(dest_dir) / "terraform.auto.tfvars.json"
    path.write_text(json.dumps(tfvars, indent=2), encoding="utf-8")
    return str(path)


def terraform_init(tf_dir: str) -> None:
    run_cmd(["terraform", "init", "-input=false"], cwd=tf_dir)


def terraform_validate(tf_dir: str) -> None:
    run_cmd(["terraform", "validate"], cwd=tf_dir)


def terraform_plan(tf_dir: str) -> None:
    run_cmd(["terraform", "plan", "-input=false"], cwd=tf_dir)


def terraform_apply(tf_dir: str, auto_approve: bool = True) -> None:
    cmd = ["terraform", "apply", "-input=false"]
    if auto_approve:
        cmd.insert(2, "-auto-approve")
    run_cmd(cmd, cwd=tf_dir)


def terraform_output(tf_dir: str) -> dict[str, Any]:
    import subprocess
    out = subprocess.check_output(["terraform", "output", "-json"], cwd=tf_dir)
    return json.loads(out)
