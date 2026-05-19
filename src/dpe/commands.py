import os
import subprocess
from typing import Sequence


class DPECommandError(RuntimeError):
    pass


def run_cmd(cmd: Sequence[str], cwd: str | None = None, env: dict[str, str] | None = None) -> None:
    print(f"[DPE] Executing: {' '.join(cmd)}")
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    proc = subprocess.Popen(cmd, cwd=cwd, env=merged_env)
    proc.communicate()
    if proc.returncode != 0:
        raise DPECommandError(f"Command failed with exit code {proc.returncode}: {' '.join(cmd)}")
