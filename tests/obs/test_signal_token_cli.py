"""The signal token provisioning CLI and the bundled-mode default backend."""
from __future__ import annotations
import stat
import pytest
from dpe.secrets import PLATFORM_FILE_BACKEND, TENANT_NAME_PREFIXES, PlatformFileSecretBackend, SecretResolver
from dpe_obs import signal_token_cli
from dpe_obs.signal_token import signal_token_ref

TENANT = "00000000-0000-4000-8000-000000000001"


def test_bundled_mode_defaults_to_platform_file_and_external_to_aws():
    assert signal_token_ref(TENANT, {"DPE_ELASTICSEARCH_MODE": "bundled"}).backend == PLATFORM_FILE_BACKEND
    assert signal_token_ref(TENANT, {}).backend == "aws-secretsmanager"
    explicit = {"DPE_ELASTICSEARCH_MODE": "bundled", "DPE_KIBANA_SIGNAL_SECRET_BACKEND": "aws-secretsmanager"}
    assert signal_token_ref(TENANT, explicit).backend == "aws-secretsmanager"


@pytest.mark.parametrize("layout", ["tree", "flat"])
def test_file_target_creates_a_0400_file_the_backend_can_read(tmp_path, capsys, layout):
    argv = ["create", "--tenant", TENANT, "--target", "file", "--root", str(tmp_path), "--layout", layout]
    assert signal_token_cli.main(argv, {}) == 0
    out = capsys.readouterr()
    path = (tmp_path / f"tenants.{TENANT}.kibana-signal-token" if layout == "flat"
            else tmp_path / "tenants" / TENANT / "kibana-signal-token")
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    token = path.read_text().strip()
    assert len(token) >= 43 and token not in out.out and token not in out.err
    resolver = SecretResolver({PLATFORM_FILE_BACKEND: PlatformFileSecretBackend(str(tmp_path), layout)},
                              name_prefixes=TENANT_NAME_PREFIXES)
    ref = signal_token_ref(TENANT, {"DPE_ELASTICSEARCH_MODE": "bundled"})
    assert resolver.resolve(ref, TENANT).reveal() == token
    assert signal_token_cli.main(argv, {}) == 1  # an existing token is not replaced without --rotate
    assert path.read_text().strip() == token
    assert signal_token_cli.main(argv + ["--rotate"], {}) == 0
    assert path.read_text().strip() != token


def test_k8s_secret_target_prints_a_manifest_and_a_bad_tenant_fails(capsys):
    argv = ["create", "--tenant", TENANT, "--target", "k8s-secret", "--namespace", "dpe"]
    assert signal_token_cli.main(argv, {}) == 0
    manifest = capsys.readouterr().out
    assert "kind: Secret" in manifest and f"tenants.{TENANT}.kibana-signal-token:" in manifest
    assert signal_token_cli.main(["create", "--tenant", "../x", "--target", "k8s-secret"], {}) == 1
