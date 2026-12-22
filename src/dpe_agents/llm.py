"""LLM abstraction: redaction of prompts and replies, deterministic fallback on error or timeout."""

from __future__ import annotations
import re
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from typing import Any, Callable, Iterable
from dpe.secrets import redact_sensitive_mapping
from dpe_agents.contract import LLMProvider, ToolSpec

REDACTED = "[REDACTED]"
_SENSITIVE_KEY = r"(?:pass(?:word|wd)?|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential)"
_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
]
_KV = re.compile(r"(?i)(\b[\w.-]*" + _SENSITIVE_KEY + r"[\w.-]*[\"']?\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)")


class Redactor:
    """Masks secret-looking text, and every exact value registered with ``add_known``."""

    def __init__(self, known_values: Iterable[str] = ()) -> None:
        self._known: set[str] = set()
        for value in known_values:
            self.add_known(value)

    def add_known(self, value: str) -> None:
        if value and len(value) >= 4:
            self._known.add(value)

    def redact_text(self, text: str) -> str:
        for value in sorted(self._known, key=len, reverse=True):
            text = text.replace(value, REDACTED)
        for pattern in _PATTERNS:
            text = pattern.sub(REDACTED, text)
        return _KV.sub(lambda m: m.group(1) + REDACTED, text)

    def redact(self, value: Any) -> Any:
        """Redact strings, and values under sensitive keys, anywhere inside nested dicts and lists."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            masked = redact_sensitive_mapping(value)
            return {k: (v if v == REDACTED else self.redact(v)) for k, v in masked.items()}
        if isinstance(value, (list, tuple)):
            return [self.redact(v) for v in value]
        return value


class RedactingLLMProvider:
    """Wraps an LLMProvider. Redacts the prompt before and the reply after the call.
    On any error or timeout the deterministic ``fallback`` answers and ``last_fallback`` is true.
    """

    def __init__(self, inner: LLMProvider, fallback: Callable[..., str], redactor: Redactor, timeout: float) -> None:
        self.inner = inner
        self.fallback = fallback
        self.redactor = redactor
        self.timeout = timeout
        self.last_fallback = False

    def complete_with_status(self, prompt: str, tools: list[ToolSpec] | None = None) -> tuple[str, bool]:
        safe_prompt = self.redactor.redact_text(prompt)
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            reply = pool.submit(self.inner.complete, safe_prompt, tools).result(timeout=self.timeout)
            if not isinstance(reply, str):
                raise TypeError("LLM reply is not text")
            return self.redactor.redact_text(reply), False
        except (FutureTimeout, Exception):  # noqa: BLE001 - any provider failure takes the deterministic path
            return self.redactor.redact_text(self.fallback(safe_prompt, tools)), True
        finally:
            pool.shutdown(wait=False)

    def complete(self, prompt: str, tools: list[ToolSpec] | None = None) -> str:
        text, self.last_fallback = self.complete_with_status(prompt, tools)
        return text
