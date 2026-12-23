"""``StorageClient`` for the tenant's own S3 bucket and DynamoDB lock table (state-backend.md, ``tenant_account``).

Clients are built from the explicit credentials of the tenant's connection, never the ambient credential chain.
Terraform's own lock item (``{bucket}/{key}``) is only read here. The pre-run lock check writes a separate probe item
(``{bucket}/{key}-dpe-preflight``) that only its owner token can delete. Provider error text is dropped: every
failure is raised with a fixed message.
"""
from __future__ import annotations

import secrets as _secrets
from typing import Any, Callable, Mapping

from dpe.secrets import SecretResolver
from dpe_state.models import BackendUnreachableError, LockHandle, LockUnavailableError, StateBackendError
from dpe_store.models import TenantAccount

CredentialsFor = Callable[[TenantAccount], Mapping[str, str]]
ClientFactory = Callable[[str, Mapping[str, str], "str | None"], Any]

_LOCK_ID = "LockID"
_NO_ENCRYPTION = "ServerSideEncryptionConfigurationNotFoundError"
_CONDITION_FAILED = "ConditionalCheckFailedException"


def _default_client_factory(service: str, env: Mapping[str, str], region: str | None) -> Any:
    import boto3  # imported on first use only
    return boto3.client(
        service, aws_access_key_id=env["AWS_ACCESS_KEY_ID"], aws_secret_access_key=env["AWS_SECRET_ACCESS_KEY"],
        aws_session_token=env.get("AWS_SESSION_TOKEN"), region_name=region or env.get("AWS_REGION"))


def _error_code(exc: BaseException) -> str:
    response = getattr(exc, "response", None)
    error = response.get("Error") if isinstance(response, Mapping) else None
    code = error.get("Code") if isinstance(error, Mapping) else None
    return code if isinstance(code, str) else ""


class AwsStorageClient:
    """Implements ``StorageClient`` with S3 and DynamoDB."""

    def __init__(self, credentials_for: CredentialsFor, client_factory: ClientFactory | None = None) -> None:
        self._credentials_for = credentials_for
        self._client_factory = client_factory or _default_client_factory

    # ---- StorageClient ------------------------------------------------------------------------------------
    def check_access(self, account: TenantAccount, config: Mapping[str, str], resolver: SecretResolver) -> bool:
        bucket, key = config["bucket"], f"tenants/{account.tenant_id}/.dpe-verify/probe"
        s3 = self._client(account, config, "s3")
        try:
            s3.head_bucket(Bucket=bucket)
            s3.put_object(Bucket=bucket, Key=key, Body=b"dpe-verify")
            body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
            s3.delete_object(Bucket=bucket, Key=key)
        except Exception:
            raise BackendUnreachableError("state bucket access check failed") from None
        return body == b"dpe-verify"

    def check_encryption(self, account: TenantAccount, config: Mapping[str, str], resolver: SecretResolver) -> bool:
        s3 = self._client(account, config, "s3")
        try:
            rules = s3.get_bucket_encryption(Bucket=config["bucket"])["ServerSideEncryptionConfiguration"]["Rules"]
        except Exception as exc:
            if _error_code(exc) == _NO_ENCRYPTION:
                return False
            raise BackendUnreachableError("state bucket encryption check failed") from None
        return len(rules) > 0

    def check_lock(self, account: TenantAccount, config: Mapping[str, str], resolver: SecretResolver) -> bool:
        table = config.get("lock_table")
        if not table:
            return False
        ddb = self._client(account, config, "dynamodb")
        item = {_LOCK_ID: {"S": f"{config['bucket']}/.dpe-verify-lock"}}
        try:
            if ddb.describe_table(TableName=table)["Table"]["TableStatus"] != "ACTIVE":
                return False
            ddb.put_item(TableName=table, Item=item, ConditionExpression=f"attribute_not_exists({_LOCK_ID})")
            ddb.delete_item(TableName=table, Key=item)
        except Exception:
            raise BackendUnreachableError("state lock check failed") from None
        return True

    def acquire_lock(self, account: TenantAccount, config: Mapping[str, str], key: str) -> str:
        table = config.get("lock_table")
        if not table:
            raise StateBackendError("the state backend has no lock table")
        ddb = self._client(account, config, "dynamodb")
        terraform_lock = {_LOCK_ID: {"S": f"{config['bucket']}/{key}"}}
        probe = {_LOCK_ID: {"S": f"{config['bucket']}/{key}-dpe-preflight"}}
        token = _secrets.token_hex(16)
        try:
            held = "Item" in ddb.get_item(TableName=table, Key=terraform_lock, ConsistentRead=True)
        except Exception:
            raise BackendUnreachableError("state lock could not be checked") from None
        if held:
            raise LockUnavailableError("state is locked")
        try:
            ddb.put_item(TableName=table, Item={**probe, "Token": {"S": token}},
                         ConditionExpression=f"attribute_not_exists({_LOCK_ID})")
        except Exception as exc:
            if _error_code(exc) == _CONDITION_FAILED:
                raise LockUnavailableError("state is locked") from None
            raise BackendUnreachableError("state lock could not be taken") from None
        return token

    def release_lock(self, account: TenantAccount, config: Mapping[str, str], handle: LockHandle) -> None:
        table = config.get("lock_table")
        if not table:
            return
        ddb = self._client(account, config, "dynamodb")
        probe = {_LOCK_ID: {"S": f"{config['bucket']}/{handle.state_key}-dpe-preflight"}}
        try:
            ddb.delete_item(TableName=table, Key=probe, ConditionExpression="#t = :t",
                            ExpressionAttributeNames={"#t": "Token"},
                            ExpressionAttributeValues={":t": {"S": handle.token}})
        except Exception as exc:
            if _error_code(exc) == _CONDITION_FAILED:
                return  # the probe item is not ours (or already gone): leave it alone
            raise BackendUnreachableError("state lock could not be released") from None

    # ---- helpers ------------------------------------------------------------------------------------------
    def _client(self, account: TenantAccount, config: Mapping[str, str], service: str) -> Any:
        try:
            return self._client_factory(service, self._credentials_for(account), config.get("region"))
        except Exception:
            raise BackendUnreachableError("the cloud client could not be created") from None
