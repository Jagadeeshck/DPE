"""Bundled Elasticsearch and Kibana (pilot) in the Ansible install mode: the templates render with security on, no
anonymous access and no credential values. Rendering uses plain Jinja2 with the variables the roles define."""

from __future__ import annotations

import re
from pathlib import Path

import jinja2
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "ansible" / "roles"


def _render(role: str, name: str, **variables: object) -> str:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(ROLES / role / "templates")),
        keep_trailing_newline=True,
        undefined=jinja2.StrictUndefined,
    )
    return env.get_template(name).render(ansible_managed="managed", **variables)


def _elastic_defaults() -> dict:
    return yaml.safe_load((ROLES / "dpe_elastic" / "defaults" / "main.yml").read_text())


def test_elasticsearch_yml_has_security_on_and_no_anonymous_access() -> None:
    text = _render("dpe_elastic", "elasticsearch.yml.j2", **_elastic_defaults())
    config = yaml.safe_load(text)
    assert config["xpack.security.enabled"] is True
    assert config["xpack.security.http.ssl"]["enabled"] is True
    assert config["xpack.security.transport.ssl"]["enabled"] is True
    assert config["discovery.type"] == "single-node"
    assert config["network.host"] == "127.0.0.1"
    body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "anonymous" not in body
    assert not re.search(r"(?i)password|secret|api[_-]?key", body)


def test_kibana_yml_uses_tls_and_keeps_secrets_out_of_the_file() -> None:
    text = _render("dpe_elastic", "kibana.yml.j2", **_elastic_defaults())
    config = yaml.safe_load(text)
    assert config["server.ssl.enabled"] is True
    assert config["elasticsearch.hosts"] == ["https://localhost:9200"]
    assert config["elasticsearch.username"] == "kibana_system"
    body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "anonymous" not in body
    assert not re.search(r"(?i)password|encryptionKey", body)


def test_dpe_env_in_bundled_mode_sets_mode_and_urls_but_no_key_or_ca_value() -> None:
    text = _render(
        "dpe",
        "dpe.env.j2",
        dpe_elasticsearch_mode="bundled",
        dpe_database_url="postgresql://dpe@db/dpe",
        dpe_work_root="/work",
        dpe_base_dir="/opt/dpe",
        dpe_settings={"DPE_DEV_MODE": "false"},
    )
    lines = dict(line.split("=", 1) for line in text.splitlines() if "=" in line and not line.startswith("#"))
    assert lines["DPE_ELASTICSEARCH_MODE"] == "bundled"
    assert lines["DPE_ELASTICSEARCH_URL"] == "https://localhost:9200"
    assert lines["DPE_KIBANA_URL"] == "https://localhost:5601"
    assert "DPE_ELASTICSEARCH_API_KEY_FILE" not in lines and "DPE_ELASTICSEARCH_CA_BUNDLE" not in lines


def test_dpe_env_in_external_mode_is_unchanged() -> None:
    text = _render(
        "dpe",
        "dpe.env.j2",
        dpe_elasticsearch_mode="external",
        dpe_database_url="postgresql://dpe@db/dpe",
        dpe_work_root="/work",
        dpe_base_dir="/opt/dpe",
        dpe_settings={"DPE_ELASTICSEARCH_URL": "https://es.example:9200"},
    )
    assert "DPE_ELASTICSEARCH_MODE" not in text
    assert "DPE_ELASTICSEARCH_URL=https://es.example:9200" in text
    assert text.count("DPE_ELASTICSEARCH_URL") == 1


@pytest.mark.parametrize("unit", ["dpe-api", "dpe-worker", "dpe-scheduled-worker"])
def test_units_pass_the_key_and_ca_as_encrypted_credentials(unit: str) -> None:
    common = dict(
        dpe_api_user="dpe-api",
        dpe_worker_user="dpe-worker",
        dpe_scheduled_user="dpe-sched",
        dpe_group="dpe",
        dpe_config_dir="/etc/dpe",
        dpe_db_credential="/etc/dpe/credentials/dpe-db-password.cred",
        dpe_base_dir="/opt/dpe",
        dpe_api_bind="127.0.0.1",
        dpe_api_port=8000,
        dpe_work_root="/work",
        dpe_worker_module="dpe_worker",
        dpe_scheduled_module="dpe_worker.scheduled_main",
        dpe_es_api_key_credential="/etc/dpe/credentials/dpe-es-api-key.cred",
        dpe_es_ca_credential="/etc/dpe/credentials/dpe-es-ca.cred",
        dpe_signal_token_tenant_id="tenant-1",
        dpe_signal_token_credential="/etc/dpe/credentials/tenants.tenant-1.kibana-signal-token.cred",
    )
    bundled = _render("dpe", f"{unit}.service.j2", dpe_elasticsearch_mode="bundled", dpe_signal_token_enabled=True,
                      **common)
    if unit != "dpe-scheduled-worker":  # the API and the worker resolve the signal token; the scheduled worker does not
        assert ("LoadCredentialEncrypted=tenants.tenant-1.kibana-signal-token:"
                "/etc/dpe/credentials/tenants.tenant-1.kibana-signal-token.cred") in bundled
        assert "Environment=DPE_PLATFORM_SECRETS_DIR=%d" in bundled
        assert "Environment=DPE_PLATFORM_SECRETS_LAYOUT=flat" in bundled
    assert "LoadCredentialEncrypted=dpe-es-api-key:/etc/dpe/credentials/dpe-es-api-key.cred" in bundled
    assert "Environment=DPE_ELASTICSEARCH_API_KEY_FILE=%d/dpe-es-api-key" in bundled
    assert "Environment=DPE_ELASTICSEARCH_CA_BUNDLE=%d/dpe-es-ca" in bundled
    external = _render("dpe", f"{unit}.service.j2", dpe_elasticsearch_mode="external", dpe_signal_token_enabled=False,
                       **common)
    assert "dpe-es-" not in external
    assert "kibana-signal-token" not in external and "PLATFORM_SECRETS" not in external


def test_packages_are_pinned_to_one_96_version_with_sha512() -> None:
    defaults = _elastic_defaults()
    assert re.fullmatch(r"9\.6\.\d+", defaults["dpe_elastic_version"])
    for family, arches in defaults["dpe_elastic_package_sha512"].items():
        for arch, packages in arches.items():
            for package, digest in packages.items():
                assert re.fullmatch(r"[0-9a-f]{128}", digest), (family, arch, package)
    assert defaults["dpe_elastic_start_trial"] is False
