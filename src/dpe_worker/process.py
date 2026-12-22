"""Isolated process execution. The child gets exactly the environment it is given and its own process group."""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Mapping, Protocol, Sequence


@dataclass(frozen=True)
class ProcessSpec:
    """``env`` is the complete environment of the child. Nothing is inherited from the worker."""
    argv: Sequence[str]
    cwd: str
    env: Mapping[str, str] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class ProcessResult:
    returncode: int
    cancelled: bool = False


class ProcessExecutor(Protocol):
    def run(self, spec: ProcessSpec, on_line: Callable[[str], None],
            cancel_check: Callable[[], bool]) -> ProcessResult: ...


class SubprocessExecutor:
    """Runs a child in a new session. On cancel: SIGTERM to the process group, SIGKILL after ``grace_seconds``."""

    def __init__(self, grace_seconds: float = 10.0, poll_interval: float = 0.05) -> None:
        self._grace = grace_seconds
        self._poll = poll_interval

    def run(self, spec: ProcessSpec, on_line: Callable[[str], None],
            cancel_check: Callable[[], bool]) -> ProcessResult:
        proc = subprocess.Popen(  # noqa: S603 - argv list, no shell, explicit environment
            list(spec.argv), cwd=spec.cwd, env=dict(spec.env), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, errors="replace", bufsize=1, start_new_session=True)
        reader = threading.Thread(target=self._pump, args=(proc, on_line), daemon=True)
        reader.start()
        cancelled = False
        try:
            while proc.poll() is None:
                if cancel_check():
                    cancelled = True
                    self._terminate(proc)
                    break
                time.sleep(self._poll)
        finally:
            if proc.poll() is None:  # an exception in cancel_check or on_line must not leak a child
                self._signal(proc, signal.SIGKILL)
            proc.wait()
            reader.join(timeout=5)
        return ProcessResult(returncode=proc.returncode, cancelled=cancelled)

    @staticmethod
    def _pump(proc: subprocess.Popen, on_line: Callable[[str], None]) -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                on_line(line.rstrip("\r\n"))
        except Exception:  # a failing callback must not stop the child from being drained
            for _ in proc.stdout:
                pass

    def _terminate(self, proc: subprocess.Popen) -> None:
        self._signal(proc, signal.SIGTERM)
        deadline = time.monotonic() + self._grace
        while proc.poll() is None and time.monotonic() < deadline:
            time.sleep(min(self._poll, 0.05))
        if proc.poll() is None:
            self._signal(proc, signal.SIGKILL)

    @staticmethod
    def _signal(proc: subprocess.Popen, sig: int) -> None:
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
