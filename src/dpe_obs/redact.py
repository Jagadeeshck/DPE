"""Text redaction for query text and error messages that leave the gateway (contract invariant 11)."""
from __future__ import annotations

import re

_PATTERNS = (
    re.compile(r"(?i)(bearer|basic|apikey)\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key|authorization)\b\s*[=:]\s*\S+"),
)


def redact_text(text: str) -> str:
    for pattern in _PATTERNS:
        text = pattern.sub(lambda m: m.group(0).split()[0].rstrip("=:") + " [REDACTED]", text)
    return text
