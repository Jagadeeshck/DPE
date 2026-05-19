import os
from pathlib import Path
from typing import Any

from .commands import run_cmd


def run_configuration_management(config_tool: str, tfvars: dict[str, Any], repo_root: str) -> None:
    tool = config_tool.lower()
    if tool == "ansible":
        print("[DPE] Running Ansible playbook...")
        run_cmd(["ansible-playbook", "-i", str(Path(repo_root)/"ansible"/"inventory.ini"), str(Path(repo_root)/"ansible"/"playbook.yml")])
    elif tool == "puppet":
        print("[DPE] Applying Puppet manifests...")
        run_cmd(["puppet", "apply", str(Path(repo_root)/"puppet"/"manifests"/"site.pp")])
    elif tool in ("scripts", "shell", "bash"):
        print("[DPE] Executing fallback shell scripts for installation...")
        base = Path(repo_root) / "scripts"
        if tfvars.get("enable_kafka"):
            run_cmd([str(base / "install_kafka.sh")])
        if tfvars.get("enable_rdbms"):
            run_cmd([str(base / "install_rdbms.sh")])
        if tfvars.get("enable_elasticsearch"):
            run_cmd([str(base / "install_elasticsearch.sh")])
        if tfvars.get("enable_spark"):
            run_cmd([str(base / "install_spark.sh")])
        run_cmd([str(base / "install_observability.sh")], env={"BACKEND": str(tfvars.get("observability_backend", "grafana"))})
    else:
        raise ValueError(f"Unsupported configuration_management: {config_tool}")
