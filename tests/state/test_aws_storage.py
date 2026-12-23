"""AwsStorageClient against fake S3 and DynamoDB clients (no boto3, no AWS)."""
from __future__ import annotations

import sys

import pytest

from dpe_providers import default_registry
from dpe_state import (
    AwsStorageClient, BackendUnreachableError, LockHandle, LockUnavailableError, StateBackendError,
    TenantAccountBackend,
)
from dpe_store.models import StateBackendStrategy as S
from state_fakes import make_setup

SENTINEL = "sentinel-secret-value-9999"
CONFIG = {"bucket": "tenant-state", "lock_table": "tenant-locks", "region": "eu-west-1"}
ENV = {"AWS_ACCESS_KEY_ID": "fake-access-key-id-0001", "AWS_SECRET_ACCESS_KEY": "fake-secret-access-key-0002",
       "AWS_SESSION_TOKEN": "fake-session-token-0003"}
KEY = "tenants/t1/projects/p1/envs/e1"


class FakeClientError(Exception):
    """Shaped like botocore's ClientError: carries ``response['Error']['Code']``."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.response = {"Error": {"Code": code, "Message": message}}


class FakeBody:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data


class FakeS3:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.rules: list = [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms"}}]
        self.encryption_error: Exception | None = None
        self.fail: dict[str, Exception] = {}
        self.ops: list[tuple[str, str]] = []

    def _maybe_fail(self, op: str) -> None:
        self.ops.append((op, ""))
        if op in self.fail:
            raise self.fail[op]

    def head_bucket(self, Bucket):
        self._maybe_fail("head_bucket")

    def put_object(self, Bucket, Key, Body):
        self._maybe_fail("put_object")
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):
        self._maybe_fail("get_object")
        return {"Body": FakeBody(self.objects[Key])}

    def delete_object(self, Bucket, Key):
        self._maybe_fail("delete_object")
        self.objects.pop(Key, None)

    def get_bucket_encryption(self, Bucket):
        if self.encryption_error is not None:
            raise self.encryption_error
        return {"ServerSideEncryptionConfiguration": {"Rules": self.rules}}


class FakeDynamo:
    def __init__(self) -> None:
        self.items: dict[str, dict] = {}
        self.status = "ACTIVE"
        self.fail: dict[str, Exception] = {}
        self.writes: list[tuple[str, str]] = []

    def _maybe_fail(self, op: str) -> None:
        if op in self.fail:
            raise self.fail[op]

    def describe_table(self, TableName):
        self._maybe_fail("describe_table")
        return {"Table": {"TableStatus": self.status}}

    def get_item(self, TableName, Key, ConsistentRead=False):
        self._maybe_fail("get_item")
        item = self.items.get(Key["LockID"]["S"])
        return {"Item": item} if item is not None else {}

    def put_item(self, TableName, Item, ConditionExpression=None):
        self._maybe_fail("put_item")
        lock_id = Item["LockID"]["S"]
        self.writes.append(("put", lock_id))
        if ConditionExpression and lock_id in self.items:
            raise FakeClientError("ConditionalCheckFailedException")
        self.items[lock_id] = Item

    def delete_item(self, TableName, Key, ConditionExpression=None, ExpressionAttributeNames=None,
                    ExpressionAttributeValues=None):
        self._maybe_fail("delete_item")
        lock_id = Key["LockID"]["S"]
        self.writes.append(("delete", lock_id))
        if ConditionExpression:
            item = self.items.get(lock_id)
            if item is None or item.get("Token") != ExpressionAttributeValues[":t"]:
                raise FakeClientError("ConditionalCheckFailedException")
        self.items.pop(lock_id, None)


class Harness:
    def __init__(self) -> None:
        self.s3, self.ddb = FakeS3(), FakeDynamo()
        self.factory_calls: list = []
        self.setup = make_setup()
        self.client = AwsStorageClient(lambda account: ENV, self._factory)

    def _factory(self, service, env, region):
        self.factory_calls.append((service, dict(env), region))
        return self.s3 if service == "s3" else self.ddb

    @property
    def account(self):
        return self.setup.account


def test_all_checks_pass_through_the_tenant_account_backend_and_leave_nothing_behind():
    h = Harness()
    record = h.setup.backend(S.tenant_account, CONFIG)
    backend = TenantAccountBackend(record, h.account, h.client, default_registry())
    check = backend.verify(h.account, resolver=None)
    assert check.passed
    assert h.s3.objects == {} and h.ddb.items == {}
    assert [op for op, _ in h.s3.ops] == ["head_bucket", "put_object", "get_object", "delete_object"]


def test_the_probe_object_lives_under_the_tenant_prefix():
    h = Harness()
    keys: list = []
    original = h.s3.put_object
    h.s3.put_object = lambda Bucket, Key, Body: (keys.append(Key), original(Bucket, Key, Body))[1]
    assert h.client.check_access(h.account, CONFIG, None) is True
    assert keys == [f"tenants/{h.account.tenant_id}/.dpe-verify/probe"]


def test_clients_are_built_from_the_explicit_credentials_and_region():
    h = Harness()
    h.client.check_access(h.account, CONFIG, None)
    h.client.check_lock(h.account, CONFIG, None)
    assert h.factory_calls == [("s3", ENV, "eu-west-1"), ("dynamodb", ENV, "eu-west-1")]


def test_each_check_fails_on_its_own():
    h = Harness()
    h.s3.fail["put_object"] = FakeClientError("AccessDenied")
    with pytest.raises(BackendUnreachableError):
        h.client.check_access(h.account, CONFIG, None)
    assert h.client.check_encryption(h.account, CONFIG, None) is True and h.client.check_lock(h.account, CONFIG, None)
    h = Harness()
    h.s3.rules = []
    assert (h.client.check_access(h.account, CONFIG, None), h.client.check_encryption(h.account, CONFIG, None),
            h.client.check_lock(h.account, CONFIG, None)) == (True, False, True)
    h = Harness()
    h.ddb.status = "CREATING"
    assert (h.client.check_access(h.account, CONFIG, None), h.client.check_encryption(h.account, CONFIG, None),
            h.client.check_lock(h.account, CONFIG, None)) == (True, True, False)


def test_missing_encryption_configuration_is_false_and_other_errors_are_unreachable():
    h = Harness()
    h.s3.encryption_error = FakeClientError("ServerSideEncryptionConfigurationNotFoundError")
    assert h.client.check_encryption(h.account, CONFIG, None) is False
    h.s3.encryption_error = FakeClientError("AccessDenied", SENTINEL)
    with pytest.raises(BackendUnreachableError) as caught:
        h.client.check_encryption(h.account, CONFIG, None)
    assert SENTINEL not in str(caught.value)


def test_no_lock_table_means_the_lock_check_is_false_and_no_lock_can_be_taken():
    h = Harness()
    config = {"bucket": "tenant-state"}
    assert h.client.check_lock(h.account, config, None) is False
    with pytest.raises(StateBackendError):
        h.client.acquire_lock(h.account, config, KEY)
    h.client.release_lock(h.account, config, LockHandle(KEY, "token"))


def test_a_held_terraform_lock_raises_lock_unavailable_and_writes_nothing():
    h = Harness()
    h.ddb.items[f"tenant-state/{KEY}"] = {"LockID": {"S": f"tenant-state/{KEY}"}, "Info": {"S": "{}"}}
    with pytest.raises(LockUnavailableError):
        h.client.acquire_lock(h.account, CONFIG, KEY)
    assert h.ddb.writes == []


def test_the_probe_item_is_released_only_with_its_own_token_and_never_touches_the_terraform_item():
    h = Harness()
    token = h.client.acquire_lock(h.account, CONFIG, KEY)
    assert list(h.ddb.items) == [f"tenant-state/{KEY}-dpe-preflight"]
    with pytest.raises(LockUnavailableError):
        h.client.acquire_lock(h.account, CONFIG, KEY)
    h.client.release_lock(h.account, CONFIG, LockHandle(KEY, "someone-elses-token"))
    assert list(h.ddb.items) == [f"tenant-state/{KEY}-dpe-preflight"]
    h.client.release_lock(h.account, CONFIG, LockHandle(KEY, token))
    assert h.ddb.items == {}
    assert all(lock_id.endswith("-dpe-preflight") for _, lock_id in h.ddb.writes)
    assert f"tenant-state/{KEY}" not in {lock_id for _, lock_id in h.ddb.writes}


def test_each_acquire_uses_a_new_token():
    h = Harness()
    first = h.client.acquire_lock(h.account, CONFIG, KEY)
    h.client.release_lock(h.account, CONFIG, LockHandle(KEY, first))
    assert h.client.acquire_lock(h.account, CONFIG, KEY) != first


def test_provider_error_text_never_reaches_a_check_result_or_error():
    h = Harness()
    h.s3.fail["head_bucket"] = RuntimeError(f"denied {SENTINEL}")
    h.ddb.fail["describe_table"] = RuntimeError(f"denied {SENTINEL}")
    record = h.setup.backend(S.tenant_account, CONFIG)
    check = TenantAccountBackend(record, h.account, h.client, default_registry()).verify(h.account, resolver=None)
    assert (check.access.ok, check.lock.ok, check.encryption.ok) == (False, False, True)
    assert SENTINEL not in check.access.message and SENTINEL not in check.lock.message
    h.ddb.fail["get_item"] = RuntimeError(SENTINEL)
    with pytest.raises(BackendUnreachableError) as caught:
        h.client.acquire_lock(h.account, CONFIG, KEY)
    assert SENTINEL not in str(caught.value) and caught.value.__cause__ is None


def test_a_failing_client_factory_is_a_fixed_message_error(monkeypatch):
    def factory(service, env, region):
        raise RuntimeError(SENTINEL)

    client = AwsStorageClient(lambda account: ENV, factory)
    with pytest.raises(BackendUnreachableError) as caught:
        client.check_access(make_setup().account, CONFIG, None)
    assert SENTINEL not in str(caught.value)
    monkeypatch.setitem(sys.modules, "boto3", None)  # default factory without boto3
    with pytest.raises(BackendUnreachableError):
        AwsStorageClient(lambda account: ENV).check_access(make_setup().account, CONFIG, None)
