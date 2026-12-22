#!/usr/bin/env python3
"""Flag Terraform files that define resources but omit the DPE tenant tags.

Usage: check_tf_tags.py [file.tf ...]   (no args: scan all *.tf under cwd)
Exit code 1 if any file with a resource block lacks a required tag key.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REQUIRED_TAGS = ("dpe_tenant", "dpe_project", "dpe_environment")
_RESOURCE = re.compile(r'^\s*resource\s+"', re.MULTILINE)
_SKIP_DIRS = {".terraform", ".git", "node_modules"}


def missing_tags(text: str) -> list[str]:
    """Return required tags absent from a Terraform file; [] if it has no resources."""
    if not _RESOURCE.search(text):
        return []
    return [t for t in REQUIRED_TAGS if t not in text]


def _collect(args: list[str]) -> list[Path]:
    if args:
        return [Path(a) for a in args if a.endswith(".tf")]
    return [p for p in Path(".").rglob("*.tf") if not _SKIP_DIRS & set(p.parts)]


def main(argv: list[str]) -> int:
    bad = 0
    for path in _collect(argv):
        if not path.is_file():
            continue
        missing = missing_tags(path.read_text(encoding="utf-8", errors="replace"))
        if missing:
            bad += 1
            print(f"{path}: missing tenant tags: {', '.join(missing)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
