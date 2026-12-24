"""Database connection settings for the control plane, workers and migrations.

``DPE_DATABASE_URL`` is the connection URL. When the password must not sit in an environment or unit file, leave it
out of the URL and set ``DPE_DATABASE_PASSWORD_FILE`` to a file that holds only the password (for example a systemd
credential, ``%d/dpe-db-password``). The URL is then built in memory. Error messages never contain the password."""
from __future__ import annotations
import os
from typing import Mapping
from urllib.parse import quote, urlsplit, urlunsplit

URL_ENV = "DPE_DATABASE_URL"
PASSWORD_FILE_ENV = "DPE_DATABASE_PASSWORD_FILE"


class DatabaseSettingsError(Exception):
    """A database setting is invalid. The message names the setting and never holds a secret value."""


def database_configured(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return bool(env.get(URL_ENV))


def resolve_database_url(env: Mapping[str, str] | None = None) -> str | None:
    """Return the database URL, or None when ``DPE_DATABASE_URL`` is unset.
    Raises DatabaseSettingsError for an unusable combination or an unreadable password file."""
    env = os.environ if env is None else env
    url = (env.get(URL_ENV) or "").strip()
    password_file = (env.get(PASSWORD_FILE_ENV) or "").strip()
    if not url:
        return None
    if not password_file:
        return url
    try:
        parts = urlsplit(url)
        has_password = parts.password is not None
        user = parts.username
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        raise DatabaseSettingsError(f"{URL_ENV} is not a valid URL") from None
    if has_password:
        raise DatabaseSettingsError(f"{URL_ENV} already holds a password; remove it or unset {PASSWORD_FILE_ENV}")
    if not user:
        raise DatabaseSettingsError(f"{URL_ENV} needs a user name when {PASSWORD_FILE_ENV} is set")
    try:
        with open(password_file, encoding="utf-8") as handle:
            password = handle.read().rstrip("\r\n")
    except OSError:
        raise DatabaseSettingsError(f"{PASSWORD_FILE_ENV} cannot be read") from None
    if not password:
        raise DatabaseSettingsError(f"{PASSWORD_FILE_ENV} is empty")
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{quote(user, safe='')}:{quote(password, safe='')}@{host}" + (f":{port}" if port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
