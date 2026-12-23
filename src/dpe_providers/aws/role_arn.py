"""The one role ARN rule for AWS. The probe path and the run path both call ``role_in_account`` before any STS call."""
from __future__ import annotations

import re

ACCOUNT_MISMATCH = "account_mismatch"
_ROLE_ARN = re.compile(r"arn:aws[a-z-]*:iam::(?P<account>\d{12}):role/[A-Za-z0-9+=,.@_/-]{1,512}\Z")


def role_arn_account(role_arn: str | None) -> str | None:
    """The account id of a well-formed role ARN, else ``None``."""
    match = _ROLE_ARN.fullmatch(role_arn) if isinstance(role_arn, str) else None
    return match.group("account") if match else None


def role_in_account(role_arn: str | None, account_id: str | None) -> bool:
    """True when ``role_arn`` is well formed and lies in ``account_id`` (the registered ``external_id``)."""
    account = role_arn_account(role_arn)
    return account is not None and account == account_id
