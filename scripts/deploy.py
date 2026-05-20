#!/usr/bin/env python3
"""CLI entry point for DPE deployments."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from dpe.config import DPEConfigError  # noqa: E402
from dpe.runner import deploy  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Deploy the DPE data platform from a config file"
    )
    parser.add_argument("config", help="Path to configuration YAML/JSON file")
    parser.add_argument(
        "--working-dir",
        default="deploy_workdir",
        help="Directory for generated Terraform files",
    )
    parser.add_argument(
        "--plan-only",
        action="store_true",
        help="Run Terraform init, validate and plan only",
    )
    args = parser.parse_args()

    try:
        result = deploy(
            args.config, working_dir=args.working_dir, plan_only=args.plan_only
        )
    except DPEConfigError as exc:
        print(f"[DPE] Configuration error: {exc}", file=sys.stderr)
        print(json.dumps(exc.errors, indent=2), file=sys.stderr)
        sys.exit(1)

    if args.plan_only:
        print("[DPE] Plan result:")
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
