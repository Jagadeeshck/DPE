"""Conformance suite, parametrized over every adapter in default_registry()."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess

import pytest

from dpe_providers.contract import ComponentSpec, ComponentType

from .conftest import PLANTED_SECRET, REPO_ROOT, TENANT, FakeBlueprint, full_blueprint

TAGS = {"dpe_tenant", "dpe_project", "dpe_environment"}


def test_capabilities_declared(adapter):
    caps = adapter.capabilities()
    assert caps
    assert all(isinstance(c.component, ComponentType) and c.modes for c in caps)
    assert len({c.component for c in caps}) == len(caps)


def test_validate_accepts_declared_and_rejects_undeclared(adapter):
    declared = {c.component: c.modes for c in adapter.capabilities()}
    for ctype, modes in declared.items():
        for mode in modes:
            assert adapter.validate(ComponentSpec(ctype.value, mode)) == []
        errors = adapter.validate(ComponentSpec(ctype.value, "no_such_mode"))
        assert errors and ctype.value in errors[0].message and adapter.provider_id in errors[0].message
    for ctype in set(ComponentType) - set(declared):
        errors = adapter.validate(ComponentSpec(ctype.value, "managed"))
        assert errors and ctype.value in errors[0].message and adapter.provider_id in errors[0].message
    assert adapter.validate(ComponentSpec("bogus", "managed"))
    assert adapter.validate(ComponentSpec("rdbms", "managed", settings={"__invalid__": 1}))


def test_render_tags_and_determinism(adapter, ctx):
    bp = full_blueprint(adapter)
    first = adapter.render(bp, ctx)
    assert first == adapter.render(bp, ctx)
    assert set(first.tags) == TAGS
    for key in TAGS:
        assert key in first.tfvars
    assert first.module_path.endswith("/blueprint")
    assert (REPO_ROOT / first.module_path).is_dir()


def test_render_has_no_secret_values(adapter, ctx):
    ref = {"backend": "env", "name": "db-pass", "scope": TENANT}
    bp = FakeBlueprint([{"type": "rdbms", "mode": "managed", "settings": {"password": ref}}])
    out = adapter.render(bp, ctx)
    assert out.tfvars["rdbms_password_secret_ref"] == "db-pass"
    assert "password" not in out.tfvars
    bad = ComponentSpec("rdbms", "managed", settings={"password": PLANTED_SECRET})
    assert adapter.validate(bad)
    bad_other = ComponentSpec("rdbms", "managed", settings={"username": "AKIAABCDEFGHIJKLMNOP"})
    assert adapter.validate(bad_other)
    with pytest.raises(ValueError) as exc:
        adapter.render(
            FakeBlueprint([{"type": "rdbms", "mode": "managed", "settings": {"password": PLANTED_SECRET}}]), ctx
        )
    assert PLANTED_SECRET not in str(exc.value)
    assert PLANTED_SECRET not in json.dumps(out.__dict__, default=str)


def test_secret_ref_of_other_tenant_rejected(adapter, ctx):
    ref = {"backend": "env", "name": "db-pass", "scope": "someone-else"}
    with pytest.raises(ValueError):
        adapter.render(FakeBlueprint([{"type": "rdbms", "mode": "managed", "settings": {"password": ref}}]), ctx)


def test_defaults_render_private(adapter, ctx):
    tfvars = adapter.render(full_blueprint(adapter), ctx).tfvars
    public = {k: v for k, v in tfvars.items() if k.endswith("_public_access")}
    assert public and not any(public.values())


def test_public_is_explicit_and_visible(adapter, ctx):
    bp = FakeBlueprint([{"type": "object_storage", "mode": "managed", "public": True}])
    assert adapter.render(bp, ctx).tfvars["object_storage_public_access"] is True


def test_backend_key(adapter, ctx):
    cfg = adapter.backend_config(ctx)
    assert "tenants/tenant-a/projects/proj1/envs/dev" in cfg.values()
    assert not any("secret" in k or "password" in k for k in cfg)
    with pytest.raises(ValueError):
        adapter.backend_config(type(ctx)(tenant_id="a/../b", project_id="p", environment_id="e"))


def test_no_network_in_render_validate_backend(adapter, ctx, monkeypatch):
    def deny(*_a, **_k):
        raise AssertionError("network call")

    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    adapter.validate(ComponentSpec("rdbms", "managed"))
    adapter.render(full_blueprint(adapter), ctx)
    adapter.backend_config(ctx)


_PUBLIC_PATTERNS = [
    r"0\.0\.0\.0/0",
    r"publicly_accessible\s*=\s*true",
    r"associate_public_ip_address\s*=\s*true",
    r"access_config\s*\{",
    r"ipv4_enabled\s*=\s*true",
    r"public_network_access_enabled\s*=\s*true",
]


def _tf_files(adapter):
    base = REPO_ROOT / adapter.terraform_dir
    return sorted([*base.joinpath("modules").rglob("*.tf"), *base.joinpath("blueprint").rglob("*.tf")])


def test_module_scan_tags_and_private_defaults(adapter):
    files = _tf_files(adapter)
    assert files
    for path in files:
        text = path.read_text()
        if re.search(r'^\s*resource\s+"', text, re.MULTILINE):
            missing = [t for t in TAGS if t not in text]
            assert not missing, f"{path}: missing {missing}"
        for pattern in _PUBLIC_PATTERNS:
            assert not re.search(pattern, text), f"{path}: matches {pattern}"
    modules = {p.parent.name for p in files if p.parent.parent.name == "modules"}
    for cap in adapter.capabilities():
        assert cap.component.value in modules, f"no module for {cap.component.value}"


@pytest.mark.skipif(
    os.environ.get("DPE_CONFORMANCE_TF_PLAN") != "1",
    reason="opt-in: set DPE_CONFORMANCE_TF_PLAN=1 with sandbox read-only cloud credentials",
)
def test_plan_json_private_defaults(adapter, ctx, tmp_path):
    terraform = shutil.which("terraform")
    if not terraform:
        pytest.skip("terraform not installed")
    root = REPO_ROOT / adapter.terraform_dir / "blueprint"
    # Mock credentials do not work: the providers validate them and data sources call the cloud API. Run this
    # only in a sandbox account with read-only credentials already in the environment.
    env = {**os.environ, "TF_IN_AUTOMATION": "1"}
    tfvars = adapter.render(full_blueprint(adapter), ctx).tfvars
    (tmp_path / "t.tfvars.json").write_text(json.dumps(tfvars))
    plan = tmp_path / "plan.bin"
    subprocess.run([terraform, f"-chdir={root}", "init", "-backend=false", "-input=false"], check=True, env=env)
    subprocess.run(
        [
            terraform,
            f"-chdir={root}",
            "plan",
            "-input=false",
            "-refresh=false",
            f"-var-file={tmp_path / 't.tfvars.json'}",
            f"-out={plan}",
        ],
        check=True,
        env=env,
    )
    shown = json.loads(
        subprocess.run(
            [terraform, f"-chdir={root}", "show", "-json", str(plan)],
            check=True,
            env=env,
            capture_output=True,
            text=True,
        ).stdout
    )
    for rc in shown.get("resource_changes", []):
        after = rc["change"].get("after") or {}
        for key in (
            "publicly_accessible",
            "associate_public_ip_address",
            "ipv4_enabled",
            "public_network_access_enabled",
        ):
            assert after.get(key) is not True, f"{rc['address']}: {key} is true"
