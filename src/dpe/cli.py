"""CLI entry point for DPE deployments."""

from __future__ import annotations

import argparse
import json
import sys

from dpe.config import DPEConfigError
from dpe.runner import deploy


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
