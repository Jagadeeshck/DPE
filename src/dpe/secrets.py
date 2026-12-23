"""Secret validation, resolution, and redaction helpers."""

from __future__ import annotations

import os
import re
from typing import Any, Callable, Iterable, Mapping, Protocol, runtime_checkable

SUPPORTED_SECRET_REF_SCHEMES = (
    "aws-secretsmanager://",
    "gcp-secretmanager://",
    "azure-keyvault://",
)

PLACEHOLDER_SECRET_VALUES = {
    "changeme",
    "change-me",
    "password",
    "admin",
    "secret",
    "example",
    "chang3me!",
}

_ENV_VAR_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]*\Z")
_SENSITIVE_KEY_MARKERS = ("password", "secret", "token", "key")


def is_secret_mapping(value: object) -> bool:
    return isinstance(value, dict) and (
        "secret_ref" in value or "value_from_env" in value
    )


def _is_placeholder_secret(value: str) -> bool:
    return value.strip().lower() in PLACEHOLDER_SECRET_VALUES


def _validate_env_var_name(env_name: str, field_path: str) -> None:
    if not env_name or not _ENV_VAR_PATTERN.fullmatch(env_name):
        raise ValueError(
            f"{field_path} must use a valid environment variable name in value_from_env."
        )


def validate_secret_field(value: object, field_path: str, allow_plaintext: bool = False) -> None:
    if isinstance(value, dict):
        keys = set(value.keys())
        allowed = {"secret_ref", "value_from_env"}
        if not keys or not keys.issubset(allowed) or len(keys) != 1:
            raise ValueError(
                f"{field_path} must contain exactly one of: secret_ref, value_from_env."
            )

        if "secret_ref" in value:
            secret_ref = value["secret_ref"]
            if not isinstance(secret_ref, str) or not secret_ref.strip():
                raise ValueError(f"{field_path}.secret_ref must be a non-empty string.")
            if not secret_ref.startswith(SUPPORTED_SECRET_REF_SCHEMES):
                raise ValueError(
                    f"{field_path}.secret_ref must start with one of: "
                    f"{', '.join(SUPPORTED_SECRET_REF_SCHEMES)}"
                )
            return

        env_name = value["value_from_env"]
        if not isinstance(env_name, str):
            raise ValueError(f"{field_path}.value_from_env must be a string.")
        _validate_env_var_name(env_name, field_path)
        return

    if isinstance(value, str):
        if _is_placeholder_secret(value):
            raise ValueError(f"{field_path} contains a disallowed placeholder secret value.")
        if not allow_plaintext:
            raise ValueError(
                f"{field_path} must be a secret mapping unless allow_plaintext_secrets is true."
            )
        return

    raise ValueError(f"{field_path} must be a string or a secret mapping.")


def resolve_secret_value(value: object, field_path: str, allow_plaintext: bool = False) -> str:
    validate_secret_field(value, field_path, allow_plaintext=allow_plaintext)

    if isinstance(value, str):
        return value

    if not isinstance(value, dict):
        raise ValueError(f"{field_path} must be a string or a secret mapping.")

    if "value_from_env" in value:
        env_name = value["value_from_env"]
        env_value = os.environ.get(env_name)
        if env_value is None or env_value == "":
            raise ValueError(
                f"{field_path} references environment variable {env_name}, but it is not set."
            )
        return env_value

    raise ValueError(
        "Secret reference resolution is not implemented yet. "
        "Use value_from_env for local deployments or add a cloud secret resolver."
    )


def _redact_nested(value: Any) -> Any:
    if isinstance(value, dict):
        return redact_sensitive_mapping(value)
    if isinstance(value, (list, tuple)):
        return [_redact_nested(item) for item in value]
    return value


def redact_sensitive_mapping(mapping: dict) -> dict:
    redacted: dict[str, Any] = {}
    for key, value in mapping.items():
        if any(marker in str(key).lower() for marker in _SENSITIVE_KEY_MARKERS):
            redacted[key] = "[REDACTED]"
            continue
        redacted[key] = _redact_nested(value)
    return redacted


REDACTED = "[REDACTED]"


class SecretScopeError(Exception):
    """The reference belongs to another tenant."""


class SecretBackendUnavailable(Exception):
    """No usable backend for the reference (not configured, or not allowed in this mode)."""


class SecretBackendDependencyMissing(SecretBackendUnavailable):
    """A backend needs an optional package that is not installed."""


class SecretValue:
    """Holds secret material. Never prints it; call reveal() at the single point of use."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return REDACTED

    def __str__(self) -> str:
        return REDACTED


@runtime_checkable
class SecretRefLike(Protocol):
    backend: str
    name: str
    scope: str


class SecretBackend(Protocol):
    def fetch(self, name: str) -> str: ...


class EnvSecretBackend:
    """Local development only: reads the value from an environment variable."""

    def fetch(self, name: str) -> str:
        value = os.environ.get(name)
        if not value:
            raise SecretBackendUnavailable("environment secret is not set")
        return value


# Secrets Manager names: letters, digits and /_+=.@- ; ARNs add ':'. No whitespace or control characters.
_AWS_SECRET_NAME = re.compile(r"^[A-Za-z0-9/_+=.@:-]{1,512}\Z")


class AwsSecretsManagerBackend:
    """Reads a string secret from AWS Secrets Manager. boto3 is imported on first fetch only."""

    def __init__(self, region: str | None = None, client_factory: Callable[[], Any] | None = None) -> None:
        self._region = region
        self._client_factory = client_factory
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            if self._client_factory is not None:
                self._client = self._client_factory()
            else:
                try:
                    import boto3
                except ImportError:
                    raise SecretBackendDependencyMissing(
                        "boto3 is not installed; the aws-secretsmanager backend is unavailable") from None
                self._client = boto3.client("secretsmanager", region_name=self._region)
        return self._client

    def fetch(self, name: str) -> str:
        if not isinstance(name, str) or not _AWS_SECRET_NAME.match(name):
            raise SecretBackendUnavailable("aws-secretsmanager secret name is invalid")
        try:
            client = self._get_client()
            response = client.get_secret_value(SecretId=name)
            value = response.get("SecretString") if isinstance(response, Mapping) else None
        except SecretBackendDependencyMissing:
            raise
        except ImportError:
            raise SecretBackendDependencyMissing(
                "boto3 is not installed; the aws-secretsmanager backend is unavailable") from None
        except Exception:
            raise SecretBackendUnavailable("aws-secretsmanager secret could not be fetched") from None
        if not isinstance(value, str) or not value:
            raise SecretBackendUnavailable("aws-secretsmanager secret has no string value")
        return value


class SecretResolver:
    """Resolves a reference inside the job that needs it, only for the owning tenant."""

    def __init__(self, backends: Mapping[str, SecretBackend] | None = None, dev_mode: bool = False) -> None:
        self._backends = dict(backends or {})
        self._dev_mode = dev_mode
        if dev_mode:
            self._backends.setdefault("env", EnvSecretBackend())

    def check(self, ref: SecretRefLike, tenant_id: str) -> SecretBackend:
        if ref.scope != tenant_id:
            raise SecretScopeError("secret reference scope does not match the tenant")
        if ref.backend == "env" and not self._dev_mode:
            raise SecretBackendUnavailable("env secret backend is allowed only in local development mode")
        backend = self._backends.get(ref.backend)
        if backend is None:
            raise SecretBackendUnavailable(f"secret backend {ref.backend} is not available")
        return backend

    def resolve(self, ref: SecretRefLike, tenant_id: str) -> SecretValue:
        backend = self.check(ref, tenant_id)
        try:
            return SecretValue(backend.fetch(ref.name))
        except SecretBackendDependencyMissing:
            raise
        except Exception:
            # Never forward the backend's own text (or its cause): it may contain the secret value.
            raise SecretBackendUnavailable(
                f"secret backend {ref.backend} could not resolve reference {ref.name}") from None


_SENSITIVE_KEY = r"(?:pass(?:word|wd)?|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential)"
_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
]
_KV = re.compile(r"(?i)(\b[\w.-]*" + _SENSITIVE_KEY + r"[\w.-]*[\"']?\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)")


class Redactor:
    """The one redactor. Masks registered secret values in text and sensitive keys in mappings.

    ``redact_text``, ``redact_values`` and ``redact_mapping`` mask registered values only. The agent layer uses
    ``scrub_text`` and ``scrub``, which also mask secret-shaped text (key=value pairs, bearer tokens, cloud access
    key ids, private key blocks). Use ``fork`` to bind the values of one job without sharing state.
    """

    def __init__(self, known_values: Iterable[str] = ()) -> None:
        self._values: set[str] = set()
        for value in known_values:
            self.add_known(value)

    def register(self, value: SecretValue) -> None:
        raw = value.reveal()
        if raw:
            self._values.add(raw)

    def add_known(self, value: str) -> None:
        """Register an exact value. Values shorter than 4 characters are ignored (they would mask ordinary text)."""
        if value and len(value) >= 4:
            self._values.add(value)

    def fork(self, extra: Iterable[SecretValue | str] = ()) -> Redactor:
        """Return a new redactor with a copy of the registered values plus ``extra``. The parent never changes."""
        child = Redactor()
        child._values = set(self._values)
        for item in extra:
            child.add_known(item.reveal() if isinstance(item, SecretValue) else item)
        return child

    def redact_text(self, text: str) -> str:
        for raw in sorted(tuple(self._values), key=len, reverse=True):
            text = text.replace(raw, REDACTED)
        return text

    def scrub_text(self, text: str) -> str:
        """Mask registered values, then secret-shaped text."""
        text = self.redact_text(text)
        for pattern in _PATTERNS:
            text = pattern.sub(REDACTED, text)
        return _KV.sub(lambda m: m.group(1) + REDACTED, text)

    def scrub(self, value: Any) -> Any:
        """``scrub_text`` on every string in nested data, and masking of values under sensitive keys."""
        if isinstance(value, str):
            return self.scrub_text(value)
        if isinstance(value, dict):
            masked = redact_sensitive_mapping(value)
            return {k: (v if v == REDACTED else self.scrub(v)) for k, v in masked.items()}
        if isinstance(value, (list, tuple)):
            return [self.scrub(v) for v in value]
        return value

    def redact_values(self, data: Any) -> Any:
        """Mask registered values anywhere in nested data, leaving keys untouched."""
        if isinstance(data, str):
            return self.redact_text(data)
        if isinstance(data, dict):
            return {k: self.redact_values(v) for k, v in data.items()}
        if isinstance(data, (list, tuple)):
            return [self.redact_values(v) for v in data]
        return data

    def redact_mapping(self, mapping: dict) -> dict:
        return self.redact_values(redact_sensitive_mapping(mapping))


def shape_scrubber() -> Redactor:
    """A new Redactor with no registered values, so it masks by key name and secret shape only. It holds no state
    from any tenant, so its output is the same for every tenant and every process. Known-value masking needs a
    Redactor scoped to one tenant and one job or request, created where the secret is resolved."""
    return Redactor()
