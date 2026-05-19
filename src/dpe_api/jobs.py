from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from dpe.secrets import redact_sensitive_mapping
from dpe_api.models import JobStatus
from dpe_api.store import InMemoryStore

RunnerFn = Callable[..., dict[str, Any]]


def _write_api_config_file(run_id: str, config: dict[str, Any], working_dir: str | None) -> str:
    base = Path(working_dir or "deploy_workdir") / "api" / run_id
    base.mkdir(parents=True, exist_ok=True)
    config_path = base / "config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    return str(config_path)


def run_deployment_job(store: InMemoryStore, run_id: str, config: dict[str, Any], action: str, runner: RunnerFn, working_dir: str | None) -> None:
    store.update_deployment_status(run_id, JobStatus.running)
    safe_config = redact_sensitive_mapping(config)
    store.append_deployment_log(run_id, f"starting {action} with config: {json.dumps(safe_config)}")
    try:
        config_path = _write_api_config_file(run_id, config, working_dir)
        # TODO: require an approved plan before apply in future iterations.
        result = runner(config_path=config_path, working_dir=working_dir or "deploy_workdir", plan_only=(action == "plan"))
        store.update_deployment_status(run_id, JobStatus.succeeded, outputs=result.get("outputs", {}))
        store.append_deployment_log(run_id, f"{action} completed")
    except Exception as exc:  # pragma: no cover
        store.update_deployment_status(run_id, JobStatus.failed, error=str(exc))
        store.append_deployment_log(run_id, f"{action} failed")
