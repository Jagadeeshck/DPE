from __future__ import annotations

from hypothesis import given, settings, strategies as st

from dpe_providers.aws import AwsAdapter
from dpe_providers.contract import ConnectionRef, RenderContext

ident = st.from_regex(r"[a-z][a-z0-9-]{0,20}", fullmatch=True)


class _BP:
    def __init__(self, components):
        self.components = components


@settings(max_examples=100)
@given(
    tenant=ident,
    project=ident,
    env=ident,
    types=st.sets(
        st.sampled_from(["streaming", "rdbms", "search", "object_storage", "compute", "observability"]), min_size=1
    ),
)
def test_render_tags_for_any_valid_blueprint(tenant, project, env, types):
    modes = {"search": "self_managed", "observability": "self_managed"}
    bp = _BP([{"type": t, "mode": modes.get(t, "managed")} for t in types])
    out = AwsAdapter().render(bp, RenderContext(tenant, project, env, region="eu-west-1"))
    assert out.tags == {"dpe_tenant": tenant, "dpe_project": project, "dpe_environment": env}
    assert out.tfvars["aws_region"] == "eu-west-1"
    assert all(out.tfvars[f"enable_{t}"] is True for t in types)


def test_backend_config_s3():
    cfg = AwsAdapter().backend_config(RenderContext("t", "p", "e", "us-east-1", state_bucket="b", state_lock_table="l"))
    assert cfg == {
        "backend": "s3",
        "bucket": "b",
        "key": "tenants/t/projects/p/envs/e",
        "encrypt": True,
        "region": "us-east-1",
        "dynamodb_table": "l",
    }


class _Resolver:
    def resolve(self, ref, tenant_id):
        return "ext-id"


def test_check_connection_probe():
    seen = {}

    def probe(conn, external_id):
        seen["ext"] = external_id
        return "111111111111"

    conn = ConnectionRef(
        "aws",
        "t",
        "111111111111",
        role="arn:aws:iam::111111111111:role/x",
        external_id_ref={"backend": "env", "name": "n", "scope": "t"},
    )
    result = AwsAdapter(probe=probe).check_connection(conn, _Resolver())
    assert result.ok and seen["ext"] == "ext-id"
    mismatch = AwsAdapter(probe=lambda c, e: "222222222222").check_connection(conn, _Resolver())
    assert not mismatch.ok


def test_check_connection_failure_hides_details():
    def boom(conn, ext):
        raise RuntimeError("secret-token-123")

    result = AwsAdapter(probe=boom).check_connection(ConnectionRef("aws", "t", "1"), _Resolver())
    assert not result.ok and "secret-token-123" not in result.message
