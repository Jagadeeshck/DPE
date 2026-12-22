"""LLM abstraction: redaction of prompts and replies, deterministic fallback on error or timeout."""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable

from dpe.secrets import Redactor, SecretValue
from dpe_agents.contract import LLMProvider, ToolSpec

# Resolved secrets of the job that is running in this context. Read by ``RedactingLLMProvider`` so one job's values
# are masked without registering them on the shared redactor.
_RUN_SECRETS: ContextVar[tuple[SecretValue | str, ...]] = ContextVar("dpe_agent_run_secrets", default=())


@contextmanager
def bound_secrets(values: Iterable[SecretValue | str]) -> Iterator[None]:
    """Bind the secret values of the current job for the duration of the block."""
    token = _RUN_SECRETS.set(tuple(values))
    try:
        yield
    finally:
        _RUN_SECRETS.reset(token)


class RedactingLLMProvider:
    """Wraps an LLMProvider. Redacts the prompt before and the reply after the call.

    On any error or timeout the deterministic ``fallback`` answers and the returned flag is true. If the fallback
    itself raises, the result is ``("", True)`` and the caller keeps its own deterministic text. The flag is only
    returned, never stored on the provider, so concurrent calls do not see each other's status.

    On timeout the future is cancelled where possible. A call that already runs in its worker thread cannot be
    interrupted in Python, so it finishes in the background and its late result is discarded.
    """

    def __init__(self, inner: LLMProvider, fallback: Callable[..., str], redactor: Redactor, timeout: float) -> None:
        self.inner = inner
        self.fallback = fallback
        self.redactor = redactor
        self.timeout = timeout

    def complete_with_status(self, prompt: str, tools: list[ToolSpec] | None = None) -> tuple[str, bool]:
        redactor = self.redactor.fork(_RUN_SECRETS.get())
        safe_prompt = redactor.scrub_text(prompt)
        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(self.inner.complete, safe_prompt, tools)
        try:
            reply = future.result(timeout=self.timeout)
            if not isinstance(reply, str):
                raise TypeError("LLM reply is not text")
            return redactor.scrub_text(reply), False
        except (FutureTimeout, Exception):  # noqa: BLE001 - any provider failure takes the deterministic path
            future.cancel()
            try:
                return redactor.scrub_text(self.fallback(safe_prompt, tools)), True
            except Exception:  # noqa: BLE001 - the caller keeps its deterministic summary
                return "", True
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def complete(self, prompt: str, tools: list[ToolSpec] | None = None) -> str:
        return self.complete_with_status(prompt, tools)[0]
