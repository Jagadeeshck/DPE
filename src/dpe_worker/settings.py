"""Worker settings read from environment variables (``python -m dpe_worker``).
An invalid value raises ``SettingsError`` that names the variable only, never the value: a setting may hold a
database URL with a password.
"""
from __future__ import annotations
import math
import re
from dataclasses import dataclass
from typing import Mapping
from dpe.db_settings import DatabaseSettingsError, resolve_database_url
from dpe.secrets import parse_dev_mode
from dpe_providers.aws.role_arn import role_arn_account

DEFAULT_WORK_ROOT = "/work"
MIN_SESSION_SECONDS = 900
MAX_SESSION_SECONDS = 43200
_TRUE = frozenset({"true", "1", "yes", "on"})
_FALSE = frozenset({"false", "0", "no", "off", ""})
_WORKER_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}\Z")
_REGION = re.compile(r"[a-z]{2}(?:-[a-z]+)+-\d{1,2}\Z")


class SettingsError(ValueError):
    """A setting is invalid. ``variable`` is the environment variable name. The message never holds the value."""

    def __init__(self, variable: str, message: str | None = None) -> None:
        super().__init__(message or f"invalid setting {variable}")
        self.variable = variable


class MissingSettingError(SettingsError):
    """A required setting is not set."""

    def __init__(self, variable: str) -> None:
        super().__init__(variable, f"{variable} is required")


def _flag(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise SettingsError(name)


def _number(env: Mapping[str, str], name: str, default: float, low: float, high: float) -> float:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        raise SettingsError(name) from None
    if not math.isfinite(value) or not low <= value <= high:
        raise SettingsError(name)
    return value


def _text(env: Mapping[str, str], name: str) -> str | None:
    raw = env.get(name)
    return raw.strip() if raw is not None and raw.strip() else None


@dataclass(frozen=True)
class WorkerSettings:
    database_url: str
    dev_mode: bool = False
    work_root: str = DEFAULT_WORK_ROOT
    terraform_bin: str = "terraform"
    terraform_root: str | None = None
    aws_secrets_region: str | None = None
    aws_session_seconds: int = 3600
    aws_secrets_reader_role_arn: str | None = None
    worker_id: str | None = None
    poll_seconds: float = 1.0
    verify_interval_seconds: float = 10.0
    run_scheduled: bool = False

    def __repr__(self) -> str:  # the database URL may hold a password
        return f"WorkerSettings(worker_id={self.worker_id!r}, dev_mode={self.dev_mode!r}, work_root={self.work_root!r})"

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "WorkerSettings":
        if _text(env, "DPE_DATABASE_URL") is None:
            raise MissingSettingError("DPE_DATABASE_URL")
        try:
            url = resolve_database_url(env)
        except DatabaseSettingsError as exc:
            raise SettingsError("DPE_DATABASE_URL", str(exc)) from None
        assert url is not None
        work_root = _text(env, "DPE_WORK_ROOT") or DEFAULT_WORK_ROOT
        if not work_root.startswith("/") or ".." in work_root.split("/"):
            raise SettingsError("DPE_WORK_ROOT")
        region = _text(env, "DPE_AWS_SECRETS_REGION") or _text(env, "AWS_REGION")
        if region is not None and not _REGION.fullmatch(region):
            raise SettingsError("DPE_AWS_SECRETS_REGION")
        session = _number(env, "DPE_AWS_SESSION_SECONDS", 3600, MIN_SESSION_SECONDS, MAX_SESSION_SECONDS)
        if session != int(session):
            raise SettingsError("DPE_AWS_SESSION_SECONDS")
        reader_role = _text(env, "DPE_AWS_SECRETS_READER_ROLE_ARN")
        if reader_role is not None and role_arn_account(reader_role) is None:
            raise SettingsError("DPE_AWS_SECRETS_READER_ROLE_ARN")
        worker_id = _text(env, "DPE_WORKER_ID")
        if worker_id is not None and not _WORKER_ID.fullmatch(worker_id):
            raise SettingsError("DPE_WORKER_ID")
        return cls(
            database_url=url,
            dev_mode=parse_dev_mode(env),
            work_root=work_root,
            terraform_bin=_text(env, "DPE_TERRAFORM_BIN") or "terraform",
            terraform_root=_text(env, "DPE_TERRAFORM_ROOT"),
            aws_secrets_region=region,
            aws_session_seconds=int(session),
            aws_secrets_reader_role_arn=reader_role,
            worker_id=worker_id,
            poll_seconds=_number(env, "DPE_WORKER_POLL_SECONDS", 1.0, 0.01, 3600),
            verify_interval_seconds=_number(env, "DPE_VERIFY_INTERVAL_SECONDS", 10.0, 0.01, 86400),
            run_scheduled=_flag(env, "DPE_WORKER_RUN_SCHEDULED", False),
        )
