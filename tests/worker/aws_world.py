"""Fakes and a tenant setup for the AWS building-block tests. No real secrets, accounts or clouds."""
from __future__ import annotations

import dataclasses
from typing import Any

from dpe_store.models import (
    ConnectionStatus, SecretRef, StateBackendStatus, StateBackendStrategy,
)
from worker_world import BLUEPRINT, START, World, make_world

ACCOUNT = "111111111111"
OTHER_ACCOUNT = "222222222222"
ROLE_ARN = f"arn:aws:iam::{ACCOUNT}:role/dpe-deployer"
EXTERNAL_ID = "external-id-for-tests-5678"
ACCESS_KEY = "fake-access-key-id-0001"
SECRET_KEY = "fake-secret-access-key-0002"
SESSION_TOKEN = "fake-session-token-0003"
SENTINEL = "sentinel-secret-value-9999"


class FakeSts:
    """STS client fake: records ``assume_role`` and ``get_caller_identity`` calls, or raises ``error``."""

    def __init__(self, error: Exception | None = None, account: str = ACCOUNT) -> None:
        self.error = error
        self.account = account
        self.assume_calls: list[dict[str, Any]] = []
        self.identity_calls = 0

    def assume_role(self, **kwargs: Any) -> dict[str, Any]:
        self.assume_calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return {"Credentials": {"AccessKeyId": ACCESS_KEY, "SecretAccessKey": SECRET_KEY,
                                "SessionToken": SESSION_TOKEN}}

    def get_caller_identity(self) -> dict[str, str]:
        self.identity_calls += 1
        if self.error is not None:
            raise self.error
        return {"Account": self.account}


def make_assume_role_world(metadata: dict[str, str] | None = None, **kwargs: Any) -> World:
    """A world whose environment is bound to an account whose connection assumes ``ROLE_ARN``."""
    world = make_world(backend=None, **kwargs)
    t = world.t
    meta = {"auth_mode": "aws_assume_role", "role_arn": ROLE_ARN, "region": "eu-west-1"}
    meta.update(metadata or {})
    secret = SecretRef(backend="aws-secretsmanager", name=f"dpe/tenants/{world.ctx.tenant_id}/ext-id",
                       scope=world.ctx.tenant_id)
    connection = t.connections.create("aws", "assume", secret, meta)
    account = t.accounts.set_status(t.accounts.create("aws", ACCOUNT, connection.id).id, ConnectionStatus.active)
    project_id = world.project_id
    environment = t.environments.create(project_id, "prod", region="eu-west-1", account_id=account.id)
    record = t.state_backends.create(environment.id, StateBackendStrategy.tenant_account,
                                     {"bucket": "tenant-state", "lock_table": "tenant-locks"})
    record = t.state_backends.set_status(record.id, StateBackendStatus.active, START)
    blueprint = t.blueprints.create_version(project_id, environment.id, BLUEPRINT)
    return dataclasses.replace(world, environment_id=environment.id, account=account, backend=record,
                               blueprint=blueprint)
