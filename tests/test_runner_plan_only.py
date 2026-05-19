from dpe import runner
from dpe.commands import run_cmd


def test_run_cmd_accepts_env(tmp_path):
    marker = tmp_path / "env.txt"
    run_cmd(["bash", "-lc", f"echo $BACKEND > {marker}"], env={"BACKEND": "grafana"})
    assert marker.read_text().strip() == "grafana"


def test_plan_only_skips_apply(monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "load_config", lambda _: {"cloud_provider": "aws", "data_platforms": {}, "configuration_management": "ansible"})
    monkeypatch.setattr(runner, "validate_config", lambda c: c)
    monkeypatch.setattr(runner, "build_tfvars", lambda *_: {})
    monkeypatch.setattr(runner, "prepare_working_dir", lambda *_: "/tmp/tf")
    monkeypatch.setattr(runner, "write_tfvars_file", lambda *_: "/tmp/tf/terraform.auto.tfvars.json")
    monkeypatch.setattr(runner, "terraform_init", lambda *_: calls.append("init"))
    monkeypatch.setattr(runner, "terraform_validate", lambda *_: calls.append("validate"))
    monkeypatch.setattr(runner, "terraform_plan", lambda *_: calls.append("plan"))
    monkeypatch.setattr(runner, "terraform_apply", lambda *_: calls.append("apply"))

    res = runner.deploy("dummy.yaml", plan_only=True)
    assert calls == ["init", "validate", "plan"]
    assert res["status"] == "planned"
