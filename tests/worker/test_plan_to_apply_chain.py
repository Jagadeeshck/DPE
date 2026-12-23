"""Plan-to-apply chain: API (queue mode) -> job queue -> worker -> fake terraform -> terminal status.
Everything outside DPE is fake: STS, S3, DynamoDB, Secrets Manager and the terraform binary. No cloud, no real
credentials. Run with ``pytest -s`` to print the step transcript.
"""
from __future__ import annotations
import json
import os
import stat
import sys
from io import BytesIO

import pytest
from fastapi.testclient import TestClient

from aws_world import ACCESS_KEY, ACCOUNT, EXTERNAL_ID, OTHER_ACCOUNT, ROLE_ARN, SECRET_KEY, SESSION_TOKEN, FakeSts
from worker_world import BLUEPRINT
from dpe.secrets import REDACTED
from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_api.app import create_app
from dpe_api.authn import ChainAuthenticator, TokenAuthenticator, hash_token
from dpe_api.dependencies import get_authenticator, get_job_queue, get_repository
from dpe_providers.aws import AwsAdapter
from dpe_providers.registry import ProviderRegistry
from dpe_state import state_key, work_dir
from dpe_store import InMemoryRepository
from dpe_store.models import RunStatus
from dpe_worker import InMemoryJobQueue, JobStatus
from dpe_worker.__main__ import build_worker
from dpe_worker.aws_credentials import session_name
from dpe_worker.settings import WorkerSettings

CONFIG = {"bucket": "tenant-state", "lock_table": "tenant-locks", "region": "eu-west-1"}
CHILD_ENV_KEYS = {"TF_IN_AUTOMATION", "TF_INPUT", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
                  "AWS_REGION", "AWS_DEFAULT_REGION", "AWS_EC2_METADATA_DISABLED"}
CREDENTIAL_VALUES = (ACCESS_KEY, SECRET_KEY, SESSION_TOKEN, EXTERNAL_ID)

FAKE_TERRAFORM = """#!{python}
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
def read(name):
    try:
        with open(name, encoding="utf-8") as handle:
            return json.load(handle)
    except OSError:
        return None
# The child env is exact. Interpreters may add these two on their own, they are not passed by DPE.
keys = sorted(k for k in os.environ if k not in ("LC_CTYPE", "__CF_USER_TEXT_ENCODING"))
record = {{"argv": sys.argv[1:], "cwd": os.getcwd(), "env_keys": keys, "backend": read("backend.tf.json"),
          "tfvars": read("terraform.auto.tfvars.json")}}
with open(os.path.join(here, "calls.jsonl"), "a", encoding="utf-8") as calls:
    calls.write(json.dumps(record) + "\\n")
if sys.argv[1] == "output":
    print(json.dumps({{"db_password": {{"sensitive": True, "value": "{secret}"}},
                      "bucket_name": {{"sensitive": False, "value": "orders-data"}}}}))
else:
    print("terraform", sys.argv[1], "ok")
    print("AWS_SECRET_ACCESS_KEY={secret}")
"""


def step(message: str) -> None:
    print(f"[chain] {message}")


class FakeS3:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def head_bucket(self, Bucket):
        return {}

    def put_object(self, Bucket, Key, Body):
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):
        return {"Body": BytesIO(self.objects[Key])}

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)

    def get_bucket_encryption(self, Bucket):
        return {"ServerSideEncryptionConfiguration": {"Rules": [{}]}}


class FakeDynamo:
    def __init__(self) -> None:
        self.items: set[str] = set()

    def describe_table(self, TableName):
        return {"Table": {"TableStatus": "ACTIVE"}}

    def put_item(self, TableName, Item, ConditionExpression=None):
        self.items.add(Item["LockID"]["S"])

    def delete_item(self, TableName, Key, **kwargs):
        self.items.discard(Key["LockID"]["S"])

    def get_item(self, TableName, Key, ConsistentRead=False):
        return {"Item": Key} if Key["LockID"]["S"] in self.items else {}


SECRETS_READER_ROLE = "arn:aws:iam::333333333333:role/dpe-secrets-reader"


class FakeSecretsManager:
    def get_secret_value(self, SecretId):
        return {"SecretString": EXTERNAL_ID}


class Chain:
    """One tenant, the API in queue mode and a worker built by ``build_worker`` with fakes."""

    def __init__(self, repo, tmp_path, identity_account: str = ACCOUNT) -> None:
        self.repo = repo
        self.queue = InMemoryJobQueue(repo) if isinstance(repo, InMemoryRepository) else self._pg_queue(repo)
        self.tenant_id = repo.platform.tenants.create("acme").id
        tokens = TokenAuthenticator(repo)
        for role in (Role.admin, Role.builder, Role.approver):
            tokens.add_hashed_token(hash_token(f"acme-{role.value}"), self.tenant_id, f"acme-{role.value}", role)
        app = create_app()
        app.dependency_overrides[get_repository] = lambda: repo
        app.dependency_overrides[get_job_queue] = lambda: self.queue
        app.dependency_overrides[get_authenticator] = lambda: ChainAuthenticator([tokens])
        self.client = TestClient(app)
        self.work_root = str(tmp_path / "work")
        self.calls_path = tmp_path / "calls.jsonl"
        terraform = tmp_path / "terraform"
        terraform.write_text(FAKE_TERRAFORM.format(python=sys.executable, secret=SECRET_KEY), encoding="utf-8")
        terraform.chmod(terraform.stat().st_mode | stat.S_IEXEC)
        self.assume_sts = FakeSts()
        self.identity_sts = FakeSts(account=identity_account)
        self.s3, self.dynamo = FakeS3(), FakeDynamo()
        registry = ProviderRegistry()
        registry.register(AwsAdapter(probe=self._probe))
        settings = WorkerSettings(database_url="unused", work_root=self.work_root, terraform_bin=str(terraform),
                                  poll_seconds=0.01, aws_secrets_reader_role_arn=SECRETS_READER_ROLE)
        self.parts = build_worker(
            settings, repo, self.queue, sts_factory=lambda region: self.assume_sts,
            identity_client_factory=lambda env: self.identity_sts,
            storage_client_factory=lambda service, env, region: self.s3 if service == "s3" else self.dynamo,
            secrets_client_factory=lambda credentials: FakeSecretsManager(),
            secrets_sts_factory=lambda region: FakeSts(), registry=registry)
        self.worker = self.parts.worker

    @staticmethod
    def _pg_queue(repo):
        from dpe_worker import PostgresJobQueue
        return PostgresJobQueue(repo)

    @staticmethod
    def _probe(conn, external_id) -> str:
        assert external_id == EXTERNAL_ID
        return ACCOUNT

    def call(self, method: str, path: str, role: str = "admin", **kwargs):
        headers = {"Authorization": f"Bearer acme-{role}"}
        return self.client.request(method, path, headers=headers, **kwargs)

    def tick(self) -> None:
        self.parts.verification.tick()

    def terraform_calls(self) -> list[dict]:
        if not self.calls_path.exists():
            return []
        return [json.loads(line) for line in self.calls_path.read_text(encoding="utf-8").splitlines()]

    def provision(self) -> dict:
        """Project, environment, connection, account (active) and a state backend still pending.
        Stops short of the last tick so a caller can try a plan first."""
        project = self.call("POST", "/v1/projects", json={"name": "orders"}).json()
        env = self.call("POST", "/v1/environments",
                        json={"name": "dev", "project_id": project["id"], "region": "eu-west-1"}).json()
        step(f"project {project['id']} and environment {env['id']} created")
        secret_ref = {"backend": "aws-secretsmanager", "name": f"dpe/tenants/{self.tenant_id}/ext-id",
                      "scope": self.tenant_id}
        connection = self.call("POST", "/v1/connections", json={
            "provider_id": "aws", "name": "main", "secret_ref": secret_ref,
            "metadata": {"auth_mode": "aws_assume_role", "role_arn": ROLE_ARN, "region": "eu-west-1"}})
        assert connection.status_code == 201, connection.text
        connection_id = connection.json()["id"]
        verify = self.call("POST", f"/v1/connections/{connection_id}/verify")
        assert (verify.status_code, verify.json()["status"]) == (202, "pending")
        step("connection verify -> 202 pending (the API makes no cloud call)")
        self.tick()
        assert self.call("GET", f"/v1/connections/{connection_id}").json()["status"] == "active"
        step("worker tick -> connection active")
        account = self.call("POST", "/v1/accounts", json={
            "provider_id": "aws", "external_id": ACCOUNT, "connection_id": connection_id})
        assert account.status_code == 201, account.text
        account_id = account.json()["id"]
        verify = self.call("POST", f"/v1/accounts/{account_id}/verify")
        assert (verify.status_code, verify.json()["status"]) == (202, "pending")
        bound = self.call("PUT", f"/v1/environments/{env['id']}/account", json={"account_id": account_id})
        assert bound.status_code == 200, bound.text
        self.tick()
        assert self.call("GET", "/v1/accounts").json()[0]["status"] == "active"
        step("account verify -> 202, worker tick (STS probe) -> account active, bound to the environment")
        put = self.call("PUT", f"/v1/environments/{env['id']}/state-backend", json={
            "strategy": "tenant_account", "account_id": account_id, "config": CONFIG})
        assert put.status_code == 200, put.text
        backend_id = put.json()["id"]
        verify = self.call("POST", f"/v1/state-backends/{backend_id}/verify")
        assert (verify.status_code, verify.json()["status"]) == (202, "pending")
        step("state backend registered and verify -> 202 pending")
        blueprint = self.call("POST", "/v1/blueprints", json={
            "project_id": project["id"], "environment_id": env["id"], "components": BLUEPRINT})
        assert blueprint.status_code == 201, blueprint.text
        return {"project": project["id"], "env": env["id"], "backend": backend_id,
                "blueprint": blueprint.json()["id"], "version": blueprint.json()["version"]}

    def plan(self, ids: dict):
        return self.call("POST", "/v1/deployments/plan",
                         json={"blueprint_id": ids["blueprint"], "blueprint_version": ids["version"]})

    def change(self, action: str, plan_id: str, ids: dict):
        return self.call("POST", f"/v1/deployments/{action}",
                         json={"plan_run_id": plan_id, "blueprint_version": ids["version"]})

    def run_body(self, run_id: str) -> dict:
        return self.call("GET", f"/v1/deployments/{run_id}").json()


@pytest.fixture
def chain(repo, tmp_path):
    return Chain(repo, tmp_path)


def _active(chain: Chain) -> dict:
    ids = chain.provision()
    chain.tick()
    backend = chain.call("GET", f"/v1/environments/{ids['env']}/state-backend").json()
    assert backend["status"] == "active"
    step("worker tick (bucket, lock table, encryption checks) -> state backend active")
    return ids


def test_plan_to_apply_to_destroy(chain: Chain) -> None:
    ids = chain.provision()
    refused = chain.plan(ids)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "state_backend_not_active"
    step("plan while the state backend is pending -> 409 state_backend_not_active")
    chain.tick()
    assert chain.call("GET", f"/v1/environments/{ids['env']}/state-backend").json()["status"] == "active"
    step("worker tick -> state backend active")

    response = chain.plan(ids)
    assert response.status_code == 202, response.text
    plan_id = response.json()["id"]
    job = chain.queue.get_for_run(chain.tenant_id, plan_id)
    assert job is not None and job.status == JobStatus.queued
    step(f"POST /v1/deployments/plan -> 202, run {plan_id}, job queued")

    assert chain.worker.run_once() is True
    body = chain.run_body(plan_id)
    assert body["status"] == RunStatus.succeeded.value, body
    assert "cost_estimate" in body["outputs"]
    step(f"worker.run_once -> run {body['status']}, outputs keep cost_estimate")

    calls = chain.terraform_calls()
    assert [c["argv"][0] for c in calls] == ["init", "validate", "plan"]
    expected = work_dir(chain.tenant_id, ids["project"], ids["env"], plan_id, root=chain.work_root)
    assert os.path.realpath(calls[0]["cwd"]).startswith(os.path.realpath(expected) + os.sep)
    step(f"terraform ran in {os.path.relpath(calls[0]['cwd'], os.path.realpath(chain.work_root))}")
    tfvars = calls[0]["tfvars"]
    assert (tfvars["dpe_tenant"], tfvars["dpe_project"], tfvars["dpe_environment"]) == (
        chain.tenant_id, ids["project"], ids["env"])
    backend = calls[0]["backend"]["terraform"]["backend"]["s3"]
    assert backend["key"] == state_key(chain.tenant_id, ids["project"], ids["env"])
    assert backend["bucket"] == "tenant-state" and backend["dynamodb_table"] == "tenant-locks"
    step(f"tfvars carry the three dpe_* tags; backend key {backend['key']} in bucket {backend['bucket']}")
    assert set(calls[0]["env_keys"]) == CHILD_ENV_KEYS
    step("child environment holds exactly the Terraform and issued AWS variables")
    mine = [c for c in chain.assume_sts.assume_calls
            if c["RoleSessionName"] == session_name(chain.tenant_id, plan_id)]
    assert len(mine) == 1 and mine[0]["RoleArn"] == ROLE_ARN and mine[0]["ExternalId"] == EXTERNAL_ID

    logs = chain.call("GET", f"/v1/deployments/{plan_id}/logs").json()
    text = json.dumps(logs)
    assert any(line["message"] == "terraform init ok" for line in logs)
    assert REDACTED in text and all(value not in text for value in CREDENTIAL_VALUES)
    assert [line["seq"] for line in logs] == sorted(line["seq"] for line in logs)
    assert set(logs[0]) == {"seq", "ts", "level", "message"}
    step(f"GET .../logs -> {len(logs)} lines, credential-shaped line masked, no credential value")

    denied = chain.change("apply", plan_id, ids)
    assert denied.status_code == 409, denied.text
    step(f"apply without approval -> 409 {denied.json()['detail']['code']}")
    approved = chain.call("POST", f"/v1/deployments/{plan_id}/approve", role="approver")
    assert approved.status_code == 200, approved.text
    step("approve (approver) -> 200")
    applied = chain.change("apply", plan_id, ids)
    assert applied.status_code == 202, applied.text
    apply_id = applied.json()["id"]
    assert chain.worker.run_once() is True
    done = chain.run_body(apply_id)
    assert done["status"] == "succeeded", done
    assert done["outputs"]["db_password"] == REDACTED and done["outputs"]["bucket_name"] == "orders-data"
    assert all(value not in json.dumps(done) for value in CREDENTIAL_VALUES)
    step("apply -> 202, worker -> succeeded, sensitive output [REDACTED], plain output kept")
    assert [c["argv"][0] for c in chain.terraform_calls()][3:] == ["init", "validate", "apply", "output"]

    no_destroy = chain.change("destroy", plan_id, ids)
    assert no_destroy.status_code == 409, no_destroy.text
    step(f"destroy with only an apply approval -> 409 {no_destroy.json()['detail']['code']}")
    destroy_approval = chain.call("POST", f"/v1/deployments/{plan_id}/approve", role="approver",
                                  json={"type": "destroy"})
    assert destroy_approval.status_code == 200, destroy_approval.text
    destroyed = chain.change("destroy", plan_id, ids)
    assert destroyed.status_code == 202, destroyed.text
    assert chain.worker.run_once() is True
    final = chain.run_body(destroyed.json()["id"])
    assert final["status"] == "succeeded", final
    assert [c["argv"][0] for c in chain.terraform_calls()][7:] == ["init", "validate", "destroy"]
    step("destroy approval -> destroy 202, worker -> succeeded")
    assert chain.queue.get_for_run(chain.tenant_id, destroyed.json()["id"]).status == JobStatus.succeeded
    assert chain.worker.run_once() is False


def test_credentials_of_another_account_fail_the_run_before_terraform(repo, tmp_path) -> None:
    chain = Chain(repo, tmp_path, identity_account=OTHER_ACCOUNT)
    ids = _active(chain)
    plan_id = chain.plan(ids).json()["id"]
    assert chain.worker.run_once() is True
    body = chain.run_body(plan_id)
    assert (body["status"], body["error"]) == ("failed", "account_mismatch")
    assert chain.terraform_calls() == []
    assert chain.queue.get_for_run(chain.tenant_id, plan_id).status == JobStatus.failed
    step(f"STS reports account {OTHER_ACCOUNT}: run failed with account_mismatch, terraform never started")


def test_cancel_of_a_queued_run_ends_job_and_run(chain: Chain) -> None:
    ids = _active(chain)
    plan_id = chain.plan(ids).json()["id"]
    cancelled = chain.call("POST", f"/v1/deployments/{plan_id}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert chain.queue.get_for_run(chain.tenant_id, plan_id).status == JobStatus.cancelled
    assert chain.worker.run_once() is False and chain.terraform_calls() == []
    again = chain.call("POST", f"/v1/deployments/{plan_id}/cancel")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "invalid_transition"
    missing = chain.call("POST", "/v1/deployments/does-not-exist/cancel")
    assert missing.status_code == 404
    step("cancel of a queued run -> run and job cancelled, nothing ran; second cancel -> 409")


def test_a_failed_enqueue_fails_the_run(chain: Chain) -> None:
    ids = _active(chain)

    def broken(*args, **kwargs):
        raise RuntimeError("queue down")

    chain.queue.enqueue = broken
    with pytest.raises(RuntimeError):
        chain.plan(ids)
    runs = chain.repo.for_tenant(_ctx(chain)).runs.list()
    assert [(r.status, r.error) for r in runs] == [(RunStatus.failed, "enqueue_failed")]


def _ctx(chain: Chain):
    return TenantContext(chain.tenant_id, "acme-admin", Role.admin, TenantStatus.active)
