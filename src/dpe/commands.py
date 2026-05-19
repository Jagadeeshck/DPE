"""Command execution helpers."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping, Sequence


class DPECommandError(RuntimeError):
    """Raised when an external command exits unsuccessfully."""

    def __init__(self, cmd: Sequence[str], returncode: int) -> None:
        self.cmd = list(cmd)
        self.returncode = returncode
        super().__init__(f"Command failed with exit code {returncode}: {' '.join(self.cmd)}")


def run_cmd(cmd: Sequence[str], cwd: str | None = None, env: Mapping[str, str] | None = None) -> int:
    """Run a command, stream its output, and raise on failure."""

    effective_env = os.environ.copy()
    if env:
        effective_env.update(env)

    print(f"[DPE] Executing: {' '.join(cmd)}")
    proc = subprocess.Popen(list(cmd), cwd=cwd, env=effective_env)
    proc.communicate()
    if proc.returncode != 0:
        raise DPECommandError(cmd, proc.returncode)
    return proc.returncode
