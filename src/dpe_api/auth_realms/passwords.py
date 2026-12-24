"""Password hashing for the native realm: argon2id, a 12 character minimum and a dummy verify for unknown users."""
from __future__ import annotations

import secrets

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 256

_hasher = PasswordHasher(type=Type.ID)
_dummy_hash: str | None = None


class PasswordPolicyError(ValueError):
    """The password does not meet the policy. The text never contains the password."""


def check_policy(password: object) -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(f"password must have at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise PasswordPolicyError(f"password must have at most {MAX_PASSWORD_LENGTH} characters")
    return password


def hash_password(password: str) -> str:
    return _hasher.hash(check_policy(password))


def verify_password(password_hash: str, password: str) -> bool:
    """Constant-time check inside argon2. Any problem with the hash or the input is a mismatch."""
    try:
        return bool(_hasher.verify(password_hash, password))
    except (VerificationError, InvalidHashError, ValueError, TypeError):
        return False


def verify_dummy(password: str) -> bool:
    """Spend the same time as a real verify when the account does not exist, so response time does not tell."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = _hasher.hash(secrets.token_urlsafe(24))
    return verify_password(_dummy_hash, password if isinstance(password, str) else "")


def generate_one_time_password() -> str:
    return secrets.token_urlsafe(18)
