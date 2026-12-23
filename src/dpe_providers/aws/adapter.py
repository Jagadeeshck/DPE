"""AWS adapter. Terraform lives in ``terraform/aws/modules`` and is composed by ``terraform/aws/blueprint``."""

from __future__ import annotations

from typing import Any, Callable, ClassVar, Mapping

from dpe_providers.aws.role_arn import ACCOUNT_MISMATCH, role_in_account
from dpe_providers.base import TerraformAdapter
from dpe_providers.contract import (
    ComponentType as C,
    ConnectionCheck,
    ConnectionRef,
    SecretResolver,
)

# probe(conn, external_id) -> AWS account id. Injectable so tests and callers need no network.
AwsProbe = Callable[[ConnectionRef, "str | None"], str]


def _sts_probe(conn: ConnectionRef, external_id: str | None) -> str:
    import boto3  # optional dependency, imported only when a connection is actually checked

    sts = boto3.client("sts", region_name=conn.region)
    if conn.role:
        args: dict[str, Any] = {"RoleArn": conn.role, "RoleSessionName": "dpe-connection-check"}
        if external_id:
            args["ExternalId"] = external_id
        creds = sts.assume_role(**args)["Credentials"]
        sts = boto3.client(
            "sts",
            region_name=conn.region,
            aws_access_key_id=creds["AccessKeyId"],
            aws_secret_access_key=creds["SecretAccessKey"],
            aws_session_token=creds["SessionToken"],
        )
    return str(sts.get_caller_identity()["Account"])


class AwsAdapter(TerraformAdapter):
    provider_id: ClassVar[str] = "aws"
    terraform_dir: ClassVar[str] = "terraform/aws"
    region_var: ClassVar[str] = "aws_region"
    capability_table: ClassVar[Mapping[C, frozenset[str]]] = {
        C.streaming: frozenset({"managed"}),
        C.rdbms: frozenset({"managed"}),
        C.search: frozenset({"self_managed"}),
        C.object_storage: frozenset({"managed"}),
        C.compute: frozenset({"managed"}),
        C.observability: frozenset({"self_managed"}),
    }
    allowed_settings: ClassVar[Mapping[C, frozenset[str]]] = {
        C.streaming: frozenset({"broker_nodes", "instance_type", "kafka_version"}),
        C.rdbms: frozenset({"engine", "instance_class", "allocated_storage", "username", "password_secret_ref"}),
        C.search: frozenset({"node_count", "instance_type", "volume_size"}),
        C.object_storage: frozenset({"bucket_name", "versioning"}),
        C.compute: frozenset({"release_label"}),
        C.observability: frozenset({"instance_type", "volume_size"}),
    }

    def __init__(self, probe: AwsProbe | None = None) -> None:
        self._probe = probe or _sts_probe

    def _backend_block(self, ctx: Any, key: str) -> dict:
        block: dict[str, Any] = {"backend": "s3", "bucket": ctx.state_bucket, "key": key, "encrypt": True}
        if ctx.region:
            block["region"] = ctx.region
        if ctx.state_lock_table:
            block["dynamodb_table"] = ctx.state_lock_table
        return block

    def check_connection(self, conn: ConnectionRef, resolver: SecretResolver) -> ConnectionCheck:
        if conn.role and not role_in_account(conn.role, conn.account_id):
            return ConnectionCheck(False, ACCOUNT_MISMATCH)  # no secret is resolved and no STS call is made
        try:
            external_id = resolver.resolve(conn.external_id_ref, conn.tenant_id) if conn.external_id_ref else None
            account = self._probe(conn, external_id)
        except ImportError:
            return ConnectionCheck(False, "boto3 is not installed; cannot check the AWS connection")
        except Exception as exc:  # message only: never echo resolver output or credentials
            return ConnectionCheck(False, f"AWS connection check failed ({type(exc).__name__})")
        if account != conn.account_id:
            return ConnectionCheck(False, ACCOUNT_MISMATCH)
        return ConnectionCheck(True, "AWS connection verified", account)
