"""Bundled Elasticsearch and Kibana (pilot): no secret literal in values, compose or Ansible defaults, images pinned by
digest, and the Helm chart renders the bundled objects only when asked."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Iterator

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "helm" / "dpe"
DB = ["--set", "database.existingSecret=dpe-db"]
SECRETISH = re.compile(r"[A-Za-z0-9+/=_-]{24,}")


def _scalars(node: Any, path: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _scalars(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _scalars(value, f"{path}[{index}]")
    elif isinstance(node, str):
        yield path, node


def _looks_like_literal_secret(path: str, value: str) -> bool:
    if (
        re.search(r"(?i)sha256|sha512|digest|image|checksum", path)
        or "@sha256:" in value
        or value.startswith("sha256:")
    ):
        return False
    return bool(SECRETISH.fullmatch(value)) and bool(re.search(r"\d", value)) and bool(re.search(r"[A-Za-z]", value))


def _helm(*args: str) -> list[dict]:
    if shutil.which("helm") is None:
        pytest.skip("helm is not installed")
    out = subprocess.run(
        ["helm", "template", "dpe", str(CHART), *DB, *args], check=True, capture_output=True, text=True, cwd=ROOT
    ).stdout
    return [doc for doc in yaml.safe_load_all(out) if doc]


def _elastic_objects(docs: list[dict]) -> list[str]:
    return [
        f"{d['kind']}/{d['metadata']['name']}"
        for d in docs
        if re.search(r"elasticsearch|kibana|es-bootstrap|es-certs|es-credentials|es-api-key", d["metadata"]["name"])
    ]


def test_default_chart_renders_no_elasticsearch_objects() -> None:
    docs = _helm()
    assert _elastic_objects(docs) == []
    envs = [
        e
        for d in docs
        if d["kind"] == "Deployment"
        for c in d["spec"]["template"]["spec"]["containers"]
        for e in c.get("env", [])
    ]
    assert {e["name"]: e.get("value") for e in envs}["DPE_ELASTICSEARCH_MODE"] == "external"
    assert not any(e["name"] == "DPE_ELASTICSEARCH_API_KEY_FILE" for e in envs)


def test_external_mode_renders_only_env_and_mounts() -> None:
    docs = _helm(
        "--set",
        "elasticsearch.external.url=https://es.example:9200",
        "--set",
        "elasticsearch.external.kibanaUrl=https://kb.example:5601",
        "--set",
        "elasticsearch.external.apiKeySecret=es-key",
        "--set",
        "elasticsearch.external.caSecret=es-ca",
    )
    assert _elastic_objects(docs) == []
    api = next(d for d in docs if d["kind"] == "Deployment" and d["metadata"]["name"].endswith("-api"))
    spec = api["spec"]["template"]["spec"]
    env = {e["name"]: e.get("value") for e in spec["containers"][0]["env"]}
    assert env["DPE_ELASTICSEARCH_URL"] == "https://es.example:9200"
    assert env["DPE_ELASTICSEARCH_API_KEY_FILE"] == "/etc/dpe/elastic/api-key/api-key"
    assert env["DPE_ELASTICSEARCH_CA_BUNDLE"] == "/etc/dpe/elastic/ca/ca.crt"
    assert {v["name"] for v in spec["volumes"]} >= {"es-ca", "es-api-key"}
    assert all(m.get("readOnly") for m in spec["containers"][0]["volumeMounts"] if m["name"].startswith("es-"))


def test_pilot_values_render_the_bundled_stack_pinned_by_digest() -> None:
    docs = _helm("-f", str(CHART / "values-pilot.yaml"))
    kinds = _elastic_objects(docs)
    for expected in (
        "StatefulSet/dpe-elasticsearch",
        "Deployment/dpe-kibana",
        "Job/dpe-es-bootstrap",
        "Service/dpe-elasticsearch",
        "Service/dpe-kibana",
        "Secret/dpe-es-credentials",
        "Secret/dpe-es-api-key",
    ):
        assert expected in kinds
    images = [
        c["image"]
        for d in docs
        if d["kind"] in ("StatefulSet", "Deployment", "Job")
        for c in d["spec"]["template"]["spec"]["containers"]
        if "elastic.co" in c["image"]
    ]
    assert images and all(re.fullmatch(r"docker\.elastic\.co/[a-z/]+:9\.6\.\d+@sha256:[0-9a-f]{64}", i) for i in images)
    assert len({i.split("@")[0].split(":")[1] for i in images}) == 1
    for doc in docs:
        if doc["kind"] == "Secret":
            continue
        for path, value in _scalars(doc):
            assert not _looks_like_literal_secret(path, value), (doc["metadata"]["name"], path)
    es = next(d for d in docs if d["kind"] == "StatefulSet")
    env = {e["name"]: e for e in es["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert (
        env["xpack.security.enabled"]["value"] == "true" and env["xpack.security.http.ssl.enabled"]["value"] == "true"
    )
    assert "valueFrom" in env["ELASTIC_PASSWORD"] and "value" not in env["ELASTIC_PASSWORD"]
    assert not any(
        c.get("securityContext", {}).get("privileged") for c in es["spec"]["template"]["spec"].get("initContainers", [])
    )
    job = next(d for d in docs if d["kind"] == "Job" and "es-bootstrap" in d["metadata"]["name"])
    script = job["spec"]["template"]["spec"]["containers"][0]["args"][0]
    assert "STARTING 30-DAY ELASTIC TRIAL LICENSE" in script


def test_trial_starts_only_with_the_explicit_flag() -> None:
    docs = _helm("-f", str(CHART / "values-pilot.yaml"), "--set", "elasticsearch.bundled.trial.start=false")
    job = next(d for d in docs if d["kind"] == "Job" and "es-bootstrap" in d["metadata"]["name"])
    script = job["spec"]["template"]["spec"]["containers"][0]["args"][0]
    assert "start_trial" not in script and "STARTING 30-DAY" not in script


def test_values_files_hold_no_secret_literal() -> None:
    for name in ("values.yaml", "values-pilot.yaml", "ci/lint-values.yaml", "ci/lint-pilot-values.yaml"):
        for path, value in _scalars(yaml.safe_load((CHART / name).read_text())):
            assert not _looks_like_literal_secret(path, value), (name, path)


def test_compose_images_are_pinned_and_environment_holds_no_secret_literal() -> None:
    compose = yaml.safe_load((ROOT / "deploy" / "compose" / "docker-compose.yml").read_text())
    elastic = {n: s for n, s in compose["services"].items() if "bundled-elastic" in s.get("profiles", [])}
    assert set(elastic) == {"elastic-setup", "elasticsearch", "elastic-bootstrap", "kibana"}
    for name, service in elastic.items():
        assert re.fullmatch(r"docker\.elastic\.co/[a-z/]+:9\.6\.\d+@sha256:[0-9a-f]{64}", service["image"]), name
    assert len({s["image"].split("@")[0].split(":")[1] for s in elastic.values()}) == 1
    for name, service in compose["services"].items():
        for path, value in _scalars(service.get("environment", {})):
            assert not _looks_like_literal_secret(path, value), (name, path)
    assert compose["services"]["elasticsearch"]["environment"]["xpack.security.enabled"] == "true"
    assert "ELASTIC_PASSWORD" not in compose["services"]["elasticsearch"]["environment"]
    text = (ROOT / "deploy" / "compose" / "bundled-elastic.env").read_text()
    assert not re.search(r"(?im)^[A-Z_]*(PASSWORD|SECRET|TOKEN)[A-Z_]*=\S", text)


def test_ansible_defaults_hold_no_secret_literal_and_the_trial_is_off() -> None:
    for role in ("dpe", "dpe_elastic"):
        defaults = yaml.safe_load((ROOT / "ansible" / "roles" / role / "defaults" / "main.yml").read_text())
        for path, value in _scalars(defaults):
            assert not _looks_like_literal_secret(path, value), (role, path)
    assert (
        yaml.safe_load((ROOT / "ansible" / "roles" / "dpe_elastic" / "defaults" / "main.yml").read_text())[
            "dpe_elastic_start_trial"
        ]
        is False
    )
