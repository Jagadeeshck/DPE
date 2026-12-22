"""Dependency license check (task 18.3, requirement 23.5).

Scans the installed Python dependency closure of requirements*.txt and the installed npm packages under
frontend/node_modules. Fails when a license is outside the approved allowlist, unless the package is on the
explicit dev-tool exception list.

Usage: python scripts/check_licenses.py [--python] [--npm]   (default: both)
"""

from __future__ import annotations

import json
import re
import sys
from importlib import metadata
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent

# Approved licenses, matched on normalized text (lowercase, no spaces, hyphens or "the").
ALLOWED_PATTERNS = [
    r"^mit(-0)?(license)?$",
    r"^bsd.*",
    r"^apache.*",
    r"^isc.*",
    r"^mpl-?2\.0$",
    r"^mozillapubliclicense2\.0.*",
    r"^psf.*",
    r"^pythonsoftwarefoundation.*",
    r"^python-?2\.0.*",
    r"^licenseref-proprietary$",
]

# GPL dev tools allowed only as non-distributed development tools. Package name -> reason.
DEV_TOOL_EXCEPTIONS: Dict[str, str] = {
    "ansible-lint": "GPL-3.0 development tool, never distributed (see THIRD_PARTY_LICENSES.md)",
    "ansible-compat": "dependency of ansible-lint, development only",
    "ansible-core": "dependency of ansible-lint, development only",
    "yamllint": "GPL-3.0 dependency of ansible-lint, development only",
    "ansible": "dependency of ansible-lint, development only",
    "caniuse-lite": "CC-BY-4.0 browser-support data, build-time only (via browserslist), not shipped",
}

# Our own packages are proprietary.
OWN_PACKAGES = {"dpe", "dpe-frontend-mvp"}

# Python packages whose metadata lacks a license but whose license is known from upstream.
KNOWN_OVERRIDES: Dict[str, str] = {}


def _norm(token: str) -> str:
    token = token.strip().lower()
    token = re.sub(r"\b(the|license|licence|version|clause|\"|')\b", "", token)
    return re.sub(r"[\s_]+", "", token)


def token_allowed(token: str) -> bool:
    raw = token.strip().lower()
    if raw in ("licenseref-proprietary", "proprietary", "unlicensed"):
        return raw == "licenseref-proprietary"
    norm = re.sub(r"[\s_]+", "", raw)
    norm = norm.replace("license", "") if norm.startswith("mit") else norm
    return any(re.match(p, norm) for p in ALLOWED_PATTERNS)


def expression_allowed(expr: str) -> bool:
    """Evaluate an SPDX-like expression: OR means any alternative, AND means all parts."""
    expr = expr.strip().strip("()")
    if not expr:
        return False
    alternatives = re.split(r"\s+OR\s+|\s+or\s+|\s*/\s*|;", expr)
    for alt in alternatives:
        parts = re.split(r"\s+AND\s+", alt.strip().strip("()"))
        parts = [re.sub(r"\s+WITH\s+.*$", "", p.strip().strip("()")) for p in parts]
        if parts and all(token_allowed(p) for p in parts):
            return True
    return False


def _python_license(dist: metadata.Distribution) -> str:
    md = dist.metadata
    expr = md.get("License-Expression")
    if expr:
        return expr
    classifiers = [c.split("::")[-1].strip() for c in md.get_all("Classifier") or [] if c.startswith("License ::")]
    classifiers = [c for c in classifiers if c not in ("OSI Approved",)]
    if classifiers:
        return " OR ".join(classifiers) if all(token_allowed(c) for c in classifiers) else " AND ".join(classifiers)
    lic = (md.get("License") or "").strip()
    if lic and len(lic) < 100 and "\n" not in lic:
        return lic
    return lic.splitlines()[0] if lic else "UNKNOWN"


def _canon(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_names(paths: Iterable[Path]) -> List[str]:
    names: List[str] = []
    for path in paths:
        for line in path.read_text().splitlines():
            line = line.split("#")[0].strip()
            m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)", line)
            if m and not line.startswith("-"):
                names.append(_canon(m.group(1)))
    return names


def python_closure(roots: Iterable[str]) -> Dict[str, metadata.Distribution]:
    installed = {_canon(d.metadata["Name"]): d for d in metadata.distributions() if d.metadata["Name"]}
    seen: Dict[str, metadata.Distribution] = {}
    stack = list(roots)
    while stack:
        name = stack.pop()
        if name in seen or name not in installed:
            continue
        dist = installed[name]
        seen[name] = dist
        for req in dist.requires or []:
            if "extra ==" in req:
                continue
            m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)", req)
            if m:
                stack.append(_canon(m.group(1)))
    return seen


def scan_python(root: Path = ROOT) -> List[Tuple[str, str]]:
    """Return (package, license) for every package in the installed closure."""
    reqs = sorted(root.glob("requirements*.txt"))
    closure = python_closure(requirement_names(reqs))
    return [(n, KNOWN_OVERRIDES.get(n) or _python_license(d)) for n, d in sorted(closure.items())]


def scan_npm(root: Path = ROOT) -> List[Tuple[str, str]]:
    modules = root / "frontend" / "node_modules"
    found: List[Tuple[str, str]] = []
    if not modules.is_dir():
        return found
    pkg_jsons = sorted(modules.glob("*/package.json")) + sorted(modules.glob("@*/*/package.json"))
    for pkg_json in pkg_jsons:
        try:
            data = json.loads(pkg_json.read_text())
        except (OSError, ValueError):
            continue
        lic = data.get("license")
        if isinstance(lic, dict):
            lic = lic.get("type")
        if not lic and isinstance(data.get("licenses"), list):
            lic = " OR ".join(str(x.get("type", "")) for x in data["licenses"] if isinstance(x, dict))
        found.append((str(data.get("name", pkg_json.parent.name)), str(lic or "UNKNOWN")))
    return sorted(set(found))


def violations(
    packages: Iterable[Tuple[str, str]], exceptions: Optional[Dict[str, str]] = None, own: Optional[set] = None
) -> List[Tuple[str, str]]:
    exceptions = DEV_TOOL_EXCEPTIONS if exceptions is None else exceptions
    own = OWN_PACKAGES if own is None else own
    bad = []
    for name, lic in packages:
        if _canon(name) in own or _canon(name) in exceptions:
            continue
        if not expression_allowed(lic):
            bad.append((name, lic))
    return bad


def main(argv: Optional[List[str]] = None) -> int:
    args = set(sys.argv[1:] if argv is None else argv)
    do_py = "--python" in args or not (args & {"--python", "--npm"})
    do_npm = "--npm" in args or not (args & {"--python", "--npm"})
    packages: List[Tuple[str, str]] = []
    if do_py:
        packages += scan_python()
    if do_npm:
        packages += scan_npm()
    bad = violations(packages)
    print(f"Scanned {len(packages)} packages.")
    for name, lic in bad:
        print(f"DISALLOWED LICENSE: {name}: {lic}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
