"""Write and read the secrets the realms own (TOTP seeds, the signing key) behind ``SecretRef`` values.

Only references are stored in the database. The value is written here once and resolved inside the job that needs
it, with the scope of the owner (the tenant id, or ``platform``). Cloud backends are injected by deployment; the
``env`` backend works only in local development mode.
"""
from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from dpe.secrets import (
    AWS_TENANT_PREFIX, LOCAL_FILE_BACKEND, LocalFileSecretBackend, SecretResolver, SecretValue,
    name_in_tenant_namespace,
)
from dpe_store.models import SecretRef
from dpe_store.models_ext import PLATFORM_SECRET_SCOPE

AWS_PLATFORM_PREFIX = "dpe/platform/"
_ENV_UNSAFE = re.compile(r"[^A-Z0-9_]")


class SecretStoreUnavailable(Exception):
    """No writer for the backend. The text never contains a secret value."""


class SecretWriter(Protocol):
    def write(self, ref: SecretRef, value: str) -> None: ...


class DevEnvSecretWriter:
    """Local development only: keeps the value in this process's environment, where ``env`` refs resolve."""

    def write(self, ref: SecretRef, value: str) -> None:
        os.environ[ref.name] = value


class LocalFileSecretWriter:
    """Writes sign-in secrets as 0600 files under ``DPE_AUTH_SECRETS_DIR`` (backend ``local-file``): no cloud secret
    manager needed. The volume must be shared by every API replica."""
    def __init__(self, backend: LocalFileSecretBackend | None = None) -> None:
        self._backend = backend or LocalFileSecretBackend.from_env()

    def write(self, ref: SecretRef, value: str) -> None:
        self._put(ref, value, False)

    def create_if_absent(self, ref: SecretRef, value: str) -> None:
        self._put(ref, value, True)

    def _put(self, ref: SecretRef, value: str, exclusive: bool) -> None:
        try:
            self._backend.write_for_tenant(ref.name, ref.scope, value, exclusive)
        except Exception:
            raise SecretStoreUnavailable("local-file secret could not be written") from None


class AwsSecretsManagerWriter:
    """Creates or updates a string secret with the process's own AWS credentials. The name must lie under
    ``dpe/tenants/<tenant>/`` (or ``dpe/platform/`` for the platform scope) and the secret is tagged ``dpe_tenant``."""

    def __init__(self, region: str | None = None, client_factory: Callable[[], Any] | None = None) -> None:
        self._region = region
        self._client_factory = client_factory

    def write(self, ref: SecretRef, value: str) -> None:
        if ref.scope == PLATFORM_SECRET_SCOPE:
            allowed = ref.name.startswith(AWS_PLATFORM_PREFIX) and len(ref.name) > len(AWS_PLATFORM_PREFIX)
        else:
            allowed = name_in_tenant_namespace(ref.name, AWS_TENANT_PREFIX, ref.scope)
        if not allowed:
            raise SecretStoreUnavailable("secret name is outside the owner namespace")
        try:
            if self._client_factory is not None:
                client = self._client_factory()
            else:
                import boto3

                client = boto3.client("secretsmanager", region_name=self._region)
            try:
                client.create_secret(
                    Name=ref.name, SecretString=value, Tags=[{"Key": "dpe_tenant", "Value": ref.scope}]
                )
            except client.exceptions.ResourceExistsException:
                client.put_secret_value(SecretId=ref.name, SecretString=value)
        except SecretStoreUnavailable:
            raise
        except Exception:
            raise SecretStoreUnavailable("aws-secretsmanager secret could not be written") from None


class SecretStore:
    def __init__(
        self, resolver: SecretResolver, writers: Mapping[str, SecretWriter] | None = None, default_backend: str = "env"
    ) -> None:
        self._resolver = resolver
        self._writers = dict(writers or {})
        self.default_backend = default_backend

    def ref_for(self, scope: str, kind: str, owner_id: str) -> SecretRef:
        """A fresh reference name for ``kind`` (``totp`` or ``signing-key``) owned by ``owner_id`` in ``scope``."""
        if self.default_backend == "env":
            name = _ENV_UNSAFE.sub("_", f"DPE_AUTH_{kind}_{owner_id}".upper())
            if not name[0].isalpha():
                name = "_" + name
            return SecretRef(backend="env", name=name, scope=scope)
        if self.default_backend == LOCAL_FILE_BACKEND:
            prefix = f"dpe/tenants/{scope}/"  # the platform owner is the directory ``platform``
        else:
            prefix = AWS_PLATFORM_PREFIX if scope == PLATFORM_SECRET_SCOPE else f"dpe/tenants/{scope}/"
        name = f"{prefix}auth/{kind}/{owner_id}"
        return SecretRef(backend=self.default_backend, name=name, scope=scope)  # type: ignore[arg-type]

    def write(self, ref: SecretRef, value: str) -> None:
        writer = self._writers.get(ref.backend)
        if writer is None:
            raise SecretStoreUnavailable(f"no writer for secret backend {ref.backend}")
        writer.write(ref, value)

    def create_if_absent(self, ref: SecretRef, make_value: Callable[[], str]) -> None:
        """Store ``make_value()`` unless the secret exists (several replicas may start together). The ``local-file``
        backend only."""
        writer = self._writers.get(ref.backend)
        if writer is None or not hasattr(writer, "create_if_absent"):
            raise SecretStoreUnavailable(f"no writer for secret backend {ref.backend}")
        writer.create_if_absent(ref, make_value())

    def read(self, ref: SecretRef, scope: str) -> SecretValue:
        """Resolve for ``scope`` (the tenant id or ``platform``). The resolver refuses a reference of another scope."""
        return self._resolver.resolve(ref, scope)


def parse_secret_ref(text: str, scope: str) -> SecretRef:
    """``aws-secretsmanager://name``, ``gcp-secretmanager://name``, ``azure-keyvault://name``, ``local-file://name`` or
    ``env://NAME``."""
    backend, sep, name = (text or "").strip().partition("://")
    if not sep or not name:
        raise ValueError("a secret reference looks like <backend>://<name>")
    return SecretRef(backend=backend, name=name, scope=scope)  # type: ignore[arg-type]
