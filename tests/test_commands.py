from __future__ import annotations

import sys

from dpe.commands import run_cmd


def test_run_cmd_accepts_env_argument() -> None:
    run_cmd(
        [
            sys.executable,
            "-c",
            "import os; raise SystemExit(0 if os.environ.get('DPE_TEST_ENV') == 'ok' else 1)",
        ],
        env={"DPE_TEST_ENV": "ok"},
    )
