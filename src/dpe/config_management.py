"""Configuration management orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .commands import run_cmd


def run_configuration_management(
    config_tool: str,
    tfvars: dict[str, Any],
    repo_root: str | Path,
) -> None:
    """Run the configured post-provisioning tool."""

    repo_root_path = Path(repo_root)
    normalized_tool = config_tool.lower()

    if normalized_tool == "ansible":
        print("[DPE] Running Ansible playbook...")
        inventory_path = repo_root_path / "ansible" / "inventory.ini"
        playbook_path = repo_root_path / "ansible" / "playbook.yml"
        run_cmd(["ansible-playbook", "-i", str(inventory_path), str(playbook_path)])
        return

    if normalized_tool == "puppet":
        print("[DPE] Applying Puppet manifests...")
        site_pp = repo_root_path / "puppet" / "manifests" / "site.pp"
        run_cmd(["puppet", "apply", str(site_pp)])
        return

    if normalized_tool in ("scripts", "shell", "bash"):
        print("[DPE] Executing fallback shell scripts for installation...")
        base_scripts = repo_root_path / "scripts"
        if tfvars.get("enable_kafka"):
            run_cmd([str(base_scripts / "install_kafka.sh")])
        if tfvars.get("enable_rdbms"):
            run_cmd([str(base_scripts / "install_rdbms.sh")])
        if tfvars.get("enable_elasticsearch"):
            run_cmd([str(base_scripts / "install_elasticsearch.sh")])
        if tfvars.get("enable_spark"):
            run_cmd([str(base_scripts / "install_spark.sh")])
        run_cmd(
            [str(base_scripts / "install_observability.sh")],
            env={"BACKEND": str(tfvars.get("observability_backend", "grafana"))},
        )
        return

    raise ValueError(f"Unsupported configuration_management: {config_tool}")
