#!/usr/bin/env python3
"""CLI entrypoint for DPE deployment."""

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_PATH = REPO_ROOT / "src"
if str(SRC_PATH) not in sys.path:
    sys.path.insert(0, str(SRC_PATH))

from dpe.config import DPEConfigError
from dpe.runner import deploy


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy the DPE data platform from a config file")
    parser.add_argument("config", help="Path to configuration YAML/JSON file")
    parser.add_argument("--working-dir", default="deploy_workdir", help="Directory for generated Terraform files")
    parser.add_argument("--plan-only", action="store_true", help="Run terraform init/validate/plan only")
    args = parser.parse_args()

    try:
        deploy(args.config, working_dir=args.working_dir, plan_only=args.plan_only)
    except DPEConfigError as exc:
        print(str(exc), file=sys.stderr)
        for err in exc.errors:
            print(f" - {err}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
