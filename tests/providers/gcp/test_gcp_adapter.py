from __future__ import annotations

import re

from hypothesis import given, settings, strategies as st

from dpe_providers.contract import ConnectionRef, RenderContext
from dpe_providers.gcp import GcpAdapter
from dpe_providers.gcp.adapter import sanitize_label

LABEL_RULE = re.compile(r"^[a-z0-9_-]{0,63}$")


class _BP:
    def __init__(self, components):
        self.components = components


@settings(max_examples=200)
@given(st.text(max_size=120))
def test_sanitized_label_values_satisfy_gcp_rules(value):
    assert LABEL_RULE.match(sanitize_label(value))


@settings(max_examples=100)
@given(
    tenant=st.from_regex(r"[A-Za-z][A-Za-z0-9._-]{0,80}", fullmatch=True),
    project=st.from_regex(r"[A-Za-z][A-Za-z0-9._-]{0,20}", fullmatch=True),
    env=st.from_regex(r"[A-Za-z][A-Za-z0-9._-]{0,20}", fullmatch=True),
)
def test_rendered_labels_satisfy_gcp_rules(tenant, project, env):
    bp = _BP([{"type": "object_storage", "mode": "managed"}])
    out = GcpAdapter().render(bp, RenderContext(tenant, project, env, region="europe-west1"))
    assert set(out.tags) == {"dpe_tenant", "dpe_project", "dpe_environment"}
    assert all(LABEL_RULE.match(v) for v in out.tags.values())
    assert all(out.tfvars[k] == v for k, v in out.tags.items())
    assert out.tfvars["gcp_region"] == "europe-west1"


def test_backend_config_gcs():
    cfg = GcpAdapter().backend_config(RenderContext("t", "p", "e", "us-central1", state_bucket="b"))
    assert cfg == {"backend": "gcs", "bucket": "b", "prefix": "tenants/t/projects/p/envs/e"}


class _Resolver:
    def resolve(self, ref, tenant_id):
        return "cred"


def test_check_connection_probe():
    conn = ConnectionRef("gcp", "t", "proj-1", role="sa@proj-1.iam.gserviceaccount.com")
    assert GcpAdapter(probe=lambda c, x: "proj-1").check_connection(conn, _Resolver()).ok
    assert not GcpAdapter(probe=lambda c, x: "other").check_connection(conn, _Resolver()).ok


def test_check_connection_failure_hides_details():
    def boom(conn, cred):
        raise RuntimeError("secret-token-123")

    result = GcpAdapter(probe=boom).check_connection(ConnectionRef("gcp", "t", "p"), _Resolver())
    assert not result.ok and "secret-token-123" not in result.message


def test_secret_ref_renders_name_only():
    ref = {"backend": "gcp-secretmanager", "name": "db-pass", "scope": "t"}
    bp = _BP([{"type": "rdbms", "mode": "managed", "settings": {"password_secret_ref": ref}}])
    out = GcpAdapter().render(bp, RenderContext("t", "p", "e"))
    assert out.tfvars["rdbms_password_secret_ref"] == "db-pass"
