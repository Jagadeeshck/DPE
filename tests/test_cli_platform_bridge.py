from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from dpe import runner
from dpe.config import DPEConfigError, load_config
from dpe.platform_bridge import (
    CLI_ENVIRONMENT_ID,
    CLI_PROJECT_ID,
    LOCK_FILE,
    cli_render_context,
    config_to_blueprint,
    local_state_backend,
    render_cli_tfvars,
)
from dpe.tenancy import DEFAULT_TENANT_ID
from dpe.tfvars import build_tfvars
from dpe_providers import default_registry
from dpe_providers.base import TerraformAdapter
from dpe_state import LockUnavailableError, StrategyNotAllowedError, ModePolicy

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "config.example.yaml"
TAG_KEYS = {"dpe_tenant", "dpe_project", "dpe_environment"}
PROVIDERS = ["aws", "gcp", "azure"]


def example_config(provider: str) -> dict:
    config = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    config["cloud_provider"] = provider
    return config


@pytest.fixture(autouse=True)
def _password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DPE_RDBMS_PASSWORD", "localdevsecret")


@pytest.mark.parametrize("provider", PROVIDERS)
def test_golden_example_config_renders_same_inputs_as_legacy_tfvars(provider: str) -> None:
    config = example_config(provider)
    legacy = build_tfvars(config, provider)
    rendered = render_cli_tfvars(config, provider)
    assert {k: v for k, v in rendered.items() if k not in TAG_KEYS} == legacy
    assert {k: rendered[k] for k in TAG_KEYS} == {
        "dpe_tenant": DEFAULT_TENANT_ID,
        "dpe_project": CLI_PROJECT_ID,
        "dpe_environment": CLI_ENVIRONMENT_ID,
    }


@pytest.mark.parametrize("provider", PROVIDERS)
def test_example_config_still_validates(provider: str, tmp_path: Path) -> None:
    config = example_config(provider)
    path = tmp_path / "c.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    assert load_config(path)["cloud_provider"] == provider


@pytest.mark.parametrize("provider", PROVIDERS)
def test_all_data_platforms_map_to_adapter_supported_components(provider: str) -> None:
    config = example_config(provider)
    blueprint = config_to_blueprint(config, provider)
    assert sorted(c["type"] for c in blueprint.components) == [
        "compute", "object_storage", "rdbms", "search", "streaming"]
    config["data_platforms"] = {"kafka": False}
    assert config_to_blueprint(config, provider).components == []


def test_adapter_validation_failure_is_a_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = default_registry().get("aws")
    monkeypatch.setattr(type(adapter), "capability_table", {})
    with pytest.raises(DPEConfigError):
        render_cli_tfvars(example_config("aws"), "aws")


def test_state_backend_uses_the_contract_state_key_and_local_path(tmp_path: Path) -> None:
    ctx = cli_render_context(example_config("aws"), "aws")
    assert ctx.tenant_id == DEFAULT_TENANT_ID
    assert ctx.region == "us-east-1"
    backend = local_state_backend(tmp_path)
    assert backend.strategy == "platform_managed"
    assert backend.init_config(ctx) == {"backend": "local", "path": str((tmp_path / "terraform.tfstate").resolve())}
    expected = f"tenants/{DEFAULT_TENANT_ID}/projects/{CLI_PROJECT_ID}/envs/{CLI_ENVIRONMENT_ID}"
    assert TerraformAdapter.state_key(ctx) == expected
    handle = backend.acquire_lock(ctx)
    assert handle.state_key == expected
    with pytest.raises(LockUnavailableError):
        backend.acquire_lock(ctx)
    backend.release_lock(handle)
    backend.release_lock(backend.acquire_lock(ctx))


def test_platform_managed_state_is_refused_outside_development_mode(tmp_path: Path) -> None:
    with pytest.raises(StrategyNotAllowedError):
        local_state_backend(tmp_path, ModePolicy(dev_mode=False))


def test_deploy_plan_only_writes_local_backend_and_releases_lock(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(example_config("aws")), encoding="utf-8")
    tf_dir = tmp_path / "work" / "aws"
    tf_dir.mkdir(parents=True)
    calls: list[str] = []
    monkeypatch.setattr(runner, "prepare_working_dir", lambda *a: str(tf_dir))
    monkeypatch.setattr(runner, "terraform_init", lambda d: calls.append("init"))
    monkeypatch.setattr(runner, "terraform_validate", lambda d: calls.append("validate"))
    monkeypatch.setattr(runner, "terraform_plan", lambda d: calls.append("plan"))
    monkeypatch.setattr(runner, "terraform_apply", lambda *a, **k: calls.append("apply"))
    result = runner.deploy(str(config_path), working_dir=str(tmp_path / "work"), plan_only=True)
    assert calls == ["init", "validate", "plan"]
    assert result["status"] == "planned"
    backend = json.loads((tf_dir / "backend.tf.json").read_text(encoding="utf-8"))
    assert backend == {"terraform": {"backend": {"local": {"path": str((tf_dir / "terraform.tfstate").resolve())}}}}
    tfvars = json.loads((tf_dir / "terraform.auto.tfvars.json").read_text(encoding="utf-8"))
    assert tfvars["dpe_tenant"] == DEFAULT_TENANT_ID
    assert not (tf_dir / LOCK_FILE).exists()


def test_deploy_releases_lock_when_terraform_fails(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(example_config("aws")), encoding="utf-8")
    tf_dir = tmp_path / "work" / "aws"
    tf_dir.mkdir(parents=True)

    def boom(_d: str) -> None:
        raise RuntimeError("init failed")

    monkeypatch.setattr(runner, "prepare_working_dir", lambda *a: str(tf_dir))
    monkeypatch.setattr(runner, "terraform_init", boom)
    with pytest.raises(RuntimeError):
        runner.deploy(str(config_path), working_dir=str(tmp_path / "work"), plan_only=True)
    assert not (tf_dir / LOCK_FILE).exists()
