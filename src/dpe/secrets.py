"""Secret validation, resolution, and redaction helpers."""

from __future__ import annotations

import os
import re
import stat
import time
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

_DEV_MODE_TRUE = frozenset({"true", "1", "yes", "on"})
_ENV_VAR_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]*\Z")
_SENSITIVE_KEY_MARKERS = ("password", "secret", "token", "key")


def parse_dev_mode(env: Mapping[str, str] | None = None) -> bool:
    """The one ``DPE_DEV_MODE`` parser for the API and the worker. Only true, 1, yes or on (any case) enable it.

    Unset, empty and unknown values mean false; it never raises (fail closed).
    """
    source = os.environ if env is None else env
    return str(source.get("DPE_DEV_MODE", "")).strip().lower() in _DEV_MODE_TRUE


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


# Secrets Manager names: letters, digits and /_+=.@- . Full ARNs (they hold ':') are refused on purpose.
_AWS_SECRET_NAME = re.compile(r"[A-Za-z0-9/_+=.@-]{1,512}\Z")
AWS_TENANT_PREFIX = "dpe/tenants/{tenant_id}/"
TENANT_TAG_KEY = "dpe_tenant"
_ROLE_ARN = re.compile(r"arn:aws[a-z-]*:iam::\d{12}:role/[A-Za-z0-9+=,.@_/-]{1,512}\Z")
_SESSION_UNSAFE = re.compile(r"[^A-Za-z0-9_+=,.@-]")
_CLIENT_REUSE_SECONDS = 600.0
def name_in_tenant_namespace(name: object, template: str, tenant_id: str) -> bool:
    """True when ``name`` is a plain name under the tenant's prefix: no ARN, no ``..``, something after the prefix."""
    if not isinstance(name, str) or not _AWS_SECRET_NAME.match(name) or ".." in name:
        return False
    prefix = template.format(tenant_id=tenant_id)
    return name.startswith(prefix) and len(name) > len(prefix)
class AwsSecretsManagerBackend:
    """Reads a string secret from AWS Secrets Manager for one tenant. boto3 is imported on first fetch only.
    The name must lie under ``dpe/tenants/<tenant_id>/``. With ``reader_role_arn`` set, each tenant reads through
    STS AssumeRole into the platform secrets-reader role with the session tag ``dpe_tenant=<tenant_id>``, so the IAM
    policy limits the session to that tenant's prefix even if a name check is bypassed. Without it, reads are refused
    unless ``allow_ambient`` is true (local development: the process's own credentials)."""
    def __init__(self, region: str | None = None,
                 client_factory: Callable[[Mapping[str, str] | None], Any] | None = None,
                 reader_role_arn: str | None = None, sts_factory: Callable[[str | None], Any] | None = None,
                 allow_ambient: bool = False, clock: Callable[[], float] = time.monotonic) -> None:
        self._region = region
        self._client_factory = client_factory
        self._reader_role_arn = reader_role_arn
        self._sts_factory = sts_factory
        self._allow_ambient = allow_ambient
        self._clock = clock
        self._clients: dict[str | None, tuple[float, Any]] = {}
    def _make_client(self, credentials: Mapping[str, str] | None) -> Any:
        if self._client_factory is not None:
            return self._client_factory(credentials)
        import boto3
        if credentials is None:
            return boto3.client("secretsmanager", region_name=self._region)
        return boto3.client("secretsmanager", region_name=self._region,
                            aws_access_key_id=credentials["AccessKeyId"],
                            aws_secret_access_key=credentials["SecretAccessKey"],
                            aws_session_token=credentials["SessionToken"])
    def _make_sts(self) -> Any:
        if self._sts_factory is not None:
            return self._sts_factory(self._region)
        import boto3
        return boto3.client("sts", region_name=self._region)
    def _client_for(self, tenant_id: str) -> Any:
        key = tenant_id if self._reader_role_arn else None
        cached = self._clients.get(key)
        if cached is not None and cached[0] > self._clock():
            return cached[1]
        if self._reader_role_arn:
            if not _ROLE_ARN.match(self._reader_role_arn):
                raise SecretBackendUnavailable("aws-secretsmanager reader role is invalid")
            granted = self._make_sts().assume_role(
                RoleArn=self._reader_role_arn,
                RoleSessionName=_SESSION_UNSAFE.sub("-", f"dpe-secrets-{tenant_id}")[:64],
                Tags=[{"Key": TENANT_TAG_KEY, "Value": tenant_id}], DurationSeconds=900)["Credentials"]
            client = self._make_client({"AccessKeyId": str(granted["AccessKeyId"]),
                                        "SecretAccessKey": str(granted["SecretAccessKey"]),
                                        "SessionToken": str(granted["SessionToken"])})
        elif self._allow_ambient:
            client = self._make_client(None)
        else:
            raise SecretBackendUnavailable("aws-secretsmanager reader role is not configured")
        self._clients[key] = (self._clock() + _CLIENT_REUSE_SECONDS, client)
        return client
    def fetch(self, name: str) -> str:
        raise SecretBackendUnavailable("aws-secretsmanager reads need a tenant binding")
    def fetch_for_tenant(self, name: str, tenant_id: str) -> str:
        if not name_in_tenant_namespace(name, AWS_TENANT_PREFIX, tenant_id):
            raise SecretScopeError("secret reference name is outside the tenant namespace")
        try:
            client = self._client_for(tenant_id)
            response = client.get_secret_value(SecretId=name)
            value = response.get("SecretString") if isinstance(response, Mapping) else None
        except SecretBackendUnavailable:
            raise
        except ImportError:
            raise SecretBackendDependencyMissing(
                "boto3 is not installed; the aws-secretsmanager backend is unavailable") from None
        except Exception:
            raise SecretBackendUnavailable("aws-secretsmanager secret could not be fetched") from None
        if not isinstance(value, str) or not value:
            raise SecretBackendUnavailable("aws-secretsmanager secret has no string value")
        return value
PLATFORM_SECRETS_DIR_ENV = "DPE_PLATFORM_SECRETS_DIR"
PLATFORM_SECRETS_LAYOUT_ENV = "DPE_PLATFORM_SECRETS_LAYOUT"
PLATFORM_FILE_BACKEND = "platform-file"
PLATFORM_FILE_MAX_BYTES = 4096
_PLATFORM_SEGMENT = re.compile(r"[A-Za-z0-9_+=@-][A-Za-z0-9_+=.@-]{0,127}\Z")
_PLATFORM_TENANT = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
class PlatformFileSecretBackend:
    """Reads a tenant's platform secret from a file under ``DPE_PLATFORM_SECRETS_DIR`` (a mounted Kubernetes Secret,
    a Docker secret or a systemd credentials directory). It is for secrets DPE itself provisions, such as the Kibana
    signal token, never for cloud credentials.
    The name ``dpe/tenants/<tenant>/<name>`` maps to ``<root>/tenants/<tenant>/<name>`` (layout ``tree``) or, for
    systemd credentials that cannot hold a ``/``, to ``<root>/tenants.<tenant>.<name>`` (layout ``flat``). A name with
    ``..``, an absolute path, a NUL or a backslash is refused. The real path of the file, after symlinks, must stay
    inside the real root. The file must be a regular file with no group or world permission bits, at most 4 KiB.
    Every failure raises ``SecretBackendUnavailable`` or ``SecretScopeError`` with fixed, value-free text."""
    def __init__(self, root: str | None = None, layout: str = "tree") -> None:
        self._root = root or None
        self._layout = layout
    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "PlatformFileSecretBackend":
        env = os.environ if environ is None else environ
        return cls(env.get(PLATFORM_SECRETS_DIR_ENV, "").strip() or None,
                   env.get(PLATFORM_SECRETS_LAYOUT_ENV, "").strip() or "tree")
    def fetch(self, name: str) -> str:
        raise SecretBackendUnavailable("platform-file reads need a tenant binding")
    def _path(self, name: object, tenant_id: str) -> str:
        if not self._root or not os.path.isabs(self._root):
            raise SecretBackendUnavailable(f"{PLATFORM_SECRETS_DIR_ENV} must be an absolute directory path")
        prefix = AWS_TENANT_PREFIX.format(tenant_id=tenant_id)
        if (not isinstance(name, str) or "\x00" in name or "\\" in name or not name.startswith(prefix)
                or not _PLATFORM_TENANT.match(tenant_id)):
            raise SecretScopeError("secret reference name is outside the tenant namespace")
        parts = name[len(prefix):].split("/")
        if not parts or any(not _PLATFORM_SEGMENT.match(p) or p in (".", "..") for p in parts):
            raise SecretScopeError("secret reference name is outside the tenant namespace")
        if self._layout == "flat":
            if len(parts) != 1 or "." in tenant_id:
                raise SecretScopeError("secret reference name is outside the tenant namespace")
            return os.path.join(self._root, f"tenants.{tenant_id}.{parts[0]}")
        if self._layout != "tree":
            raise SecretBackendUnavailable(f"{PLATFORM_SECRETS_LAYOUT_ENV} must be tree or flat")
        return os.path.join(self._root, "tenants", tenant_id, *parts)
    def fetch_for_tenant(self, name: str, tenant_id: str) -> str:
        path = self._path(name, tenant_id)
        real_root = os.path.realpath(self._root)
        real = os.path.realpath(path)
        if os.path.commonpath([real_root, real]) != real_root or real == real_root:
            raise SecretScopeError("secret reference name is outside the tenant namespace")
        try:
            fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
        except OSError:
            raise SecretBackendUnavailable("platform-file secret could not be read") from None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise SecretBackendUnavailable("platform-file secret is not a regular file")
            if info.st_mode & 0o077:
                raise SecretBackendUnavailable("platform-file secret must not be readable by group or others")
            if info.st_size > PLATFORM_FILE_MAX_BYTES:
                raise SecretBackendUnavailable("platform-file secret is too large")
            data = os.read(fd, PLATFORM_FILE_MAX_BYTES + 1)
        except SecretBackendUnavailable:
            raise
        except OSError:
            raise SecretBackendUnavailable("platform-file secret could not be read") from None
        finally:
            os.close(fd)
        if len(data) > PLATFORM_FILE_MAX_BYTES:
            raise SecretBackendUnavailable("platform-file secret is too large")
        try:
            value = data.decode("utf-8").rstrip("\r\n")
        except UnicodeDecodeError:
            raise SecretBackendUnavailable("platform-file secret is not text") from None
        if not value:
            raise SecretBackendUnavailable("platform-file secret is empty")
        return value
AUTH_SECRETS_DIR_ENV = "DPE_AUTH_SECRETS_DIR"
LOCAL_FILE_BACKEND = "local-file"


class LocalFileSecretBackend(PlatformFileSecretBackend):
    """The sign-in secrets DPE writes itself (TOTP seeds and the signing key) as files under
    ``DPE_AUTH_SECRETS_DIR``, a writable volume owned by the DPE user, for installs without a cloud secret manager.
    Names are ``dpe/tenants/<owner>/auth/<kind>/<id>`` (``platform`` is the owner of the signing key). It reads with
    the same checks as ``platform-file`` (regular file, mode 0600, real path inside the root) and writes each file
    with mode 0600 in a 0700 directory. Failures use fixed, value-free text."""
    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "LocalFileSecretBackend":
        env = os.environ if environ is None else environ
        return cls(env.get(AUTH_SECRETS_DIR_ENV, "").strip() or None, "tree")

    def _path(self, name: object, tenant_id: str) -> str:
        path = super()._path(name, tenant_id)
        prefix = AWS_TENANT_PREFIX.format(tenant_id=tenant_id) + "auth/"
        if not isinstance(name, str) or not name.startswith(prefix) or len(name) == len(prefix):
            raise SecretScopeError("secret reference name is outside the tenant namespace")
        return path

    def write_for_tenant(self, name: str, tenant_id: str, value: str, exclusive: bool = False) -> bool:
        """Store ``value``. With ``exclusive`` an existing file is kept and False is returned."""
        path = self._path(name, tenant_id)
        data = value.encode("utf-8")
        if not data or len(data) > PLATFORM_FILE_MAX_BYTES:
            raise SecretBackendUnavailable("local-file secret has an invalid size")
        real_root = os.path.realpath(self._root)
        parent = os.path.dirname(path)
        try:
            os.makedirs(parent, mode=0o700, exist_ok=True)
            if os.path.commonpath([real_root, os.path.realpath(parent)]) != real_root:
                raise SecretScopeError("secret reference name is outside the tenant namespace")
            tmp = os.path.join(parent, f".{os.path.basename(path)}.{os.urandom(6).hex()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                if exclusive:
                    try:
                        os.link(tmp, path)
                    except FileExistsError:
                        return False
                else:
                    os.replace(tmp, path)
            finally:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        except (SecretScopeError, SecretBackendUnavailable):
            raise
        except OSError:
            raise SecretBackendUnavailable("local-file secret could not be written") from None
        return True


# Name namespace per tenant for backends that read with a platform identity. See docs/install/aws-secrets-reader.md.
TENANT_NAME_PREFIXES: Mapping[str, str] = {"aws-secretsmanager": AWS_TENANT_PREFIX,
                                           PLATFORM_FILE_BACKEND: AWS_TENANT_PREFIX,
                                           LOCAL_FILE_BACKEND: AWS_TENANT_PREFIX}


class SecretResolver:
    """Resolves a reference inside the job that needs it, only for the owning tenant.

    ``name_prefixes`` maps a backend to a name template (for example ``dpe/{tenant_id}/``). A reference to such a
    backend must carry a name under that tenant's prefix, so a tenant cannot name another tenant's secret.
    """

    def __init__(self, backends: Mapping[str, SecretBackend] | None = None, dev_mode: bool = False,
                 name_prefixes: Mapping[str, str] | None = None) -> None:
        self._backends = dict(backends or {})
        self._dev_mode = dev_mode
        self._name_prefixes = dict(name_prefixes or {})
        if dev_mode:
            self._backends.setdefault("env", EnvSecretBackend())

    def check(self, ref: SecretRefLike, tenant_id: str) -> SecretBackend:
        if ref.scope != tenant_id:
            raise SecretScopeError("secret reference scope does not match the tenant")
        template = self._name_prefixes.get(ref.backend)
        if template is not None:
            if not name_in_tenant_namespace(ref.name, template, tenant_id):
                raise SecretScopeError("secret reference name is outside the tenant namespace")
        if ref.backend == "env" and not self._dev_mode:
            raise SecretBackendUnavailable("env secret backend is allowed only in local development mode")
        backend = self._backends.get(ref.backend)
        if backend is None:
            raise SecretBackendUnavailable(f"secret backend {ref.backend} is not available")
        return backend

    def resolve(self, ref: SecretRefLike, tenant_id: str) -> SecretValue:
        backend = self.check(ref, tenant_id)
        try:
            bound = getattr(backend, "fetch_for_tenant", None)
            return SecretValue(bound(ref.name, tenant_id) if bound is not None else backend.fetch(ref.name))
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
