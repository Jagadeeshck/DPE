"""SubprocessExecutor with real child processes: exact environment, cancel with SIGTERM then SIGKILL."""
from __future__ import annotations

import os
import sys
import tempfile
import time

from dpe_worker import ProcessSpec, SubprocessExecutor

PY = sys.executable
BASE_ENV: dict[str, str] = {}


def _run(code: str, env: dict[str, str], cancel=lambda: False, grace: float = 0.5, cwd: str | None = None):
    lines: list[str] = []
    executor = SubprocessExecutor(grace_seconds=grace, poll_interval=0.02)
    with tempfile.TemporaryDirectory() as tmp:
        result = executor.run(ProcessSpec([PY, "-I", "-c", code], cwd or tmp, env), lines.append, cancel)
    return result, lines


def test_child_sees_exactly_the_environment_it_was_given(monkeypatch):
    monkeypatch.setenv("WORKER_ONLY_SECRET_NAME", "must-not-leak")
    env = {"TF_IN_AUTOMATION": "1", "TF_INPUT": "0", "FAKE_CRED": "cred-value-for-tests-1234"}
    lines: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:  # /usr/bin/env prints its environment and adds nothing of its own
        result = SubprocessExecutor(poll_interval=0.02).run(ProcessSpec(["/usr/bin/env"], tmp, env), lines.append,
                                                            lambda: False)
    assert result.returncode == 0
    assert dict(line.split("=", 1) for line in lines) == env


def test_output_lines_are_streamed_and_exit_code_returned():
    result, lines = _run("import sys; print('one', flush=True); print('two', file=sys.stderr); sys.exit(3)", BASE_ENV)
    assert (result.returncode, lines) == (3, ["one", "two"])


def test_cancel_stops_a_sleeping_child_with_sigterm():
    started = time.monotonic()
    result, _ = _run("import time; time.sleep(60)", BASE_ENV, cancel=lambda: True, grace=10)
    assert result.cancelled is True
    assert result.returncode == -15  # SIGTERM
    assert time.monotonic() - started < 8


def test_cancel_kills_a_child_that_ignores_sigterm_after_the_grace_period():
    code = ("import signal, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "print('ready', flush=True)\n"
            "time.sleep(60)\n")
    seen = {"ready": False}

    def on_line_cancel() -> bool:
        return seen["ready"]

    lines: list[str] = []

    def on_line(line: str) -> None:
        lines.append(line)
        seen["ready"] = True

    executor = SubprocessExecutor(grace_seconds=0.4, poll_interval=0.02)
    with tempfile.TemporaryDirectory() as tmp:
        started = time.monotonic()
        result = executor.run(ProcessSpec([PY, "-I", "-c", code], tmp, BASE_ENV), on_line, on_line_cancel)
    assert (result.cancelled, result.returncode) == (True, -9)  # SIGKILL
    assert 0.3 < time.monotonic() - started < 8


def test_child_runs_in_its_own_session():
    result, lines = _run("import os; print(os.getsid(0) == os.getpid())", BASE_ENV)
    assert lines == ["True"]
    assert os.getsid(0) != os.getpid()
