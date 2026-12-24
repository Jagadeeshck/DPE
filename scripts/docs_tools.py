"""Documentation tooling: routes index, API reference HTML, copyright footers and accuracy checks.

Usage (from the repo root, with PYTHONPATH=src):
  python scripts/docs_tools.py build-api     # regenerate docs/api/README.md and docs/api/index.html
  python scripts/docs_tools.py check-api     # fail when docs/api is out of date
  python scripts/docs_tools.py footers       # write the copyright footer into every docs index
  python scripts/docs_tools.py check         # footers, route paths and settings named in the docs
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dpe.notice import FIRST_YEAR, notice_markdown  # noqa: E402

SPEC = ROOT / "docs" / "contracts" / "rest-api-v1.yaml"
API_DIR = ROOT / "docs" / "api"
ENV_EXAMPLE = ROOT / ".env.example"
REDOCLY = "@redocly/cli@1.34.5"  # MIT licensed, run with npx only, not a product dependency
METHODS = ("get", "put", "post", "delete", "patch", "head", "options")

# Every docs index carries the copyright footer.
DOCS_INDEXES = [
    "docs/README.md",
    "docs/api/README.md",
    "docs/architecture/overview.md",
    "docs/architecture/decisions/README.md",
    "docs/contracts/README.md",
    "docs/pilot/README.md",
    "docs/product/overview.md",
]
# Markdown trees whose route and setting names are checked.
CHECKED_TREES = ["docs/api", "docs/architecture", "docs/product"]


def load_spec() -> dict:
    return yaml.safe_load(SPEC.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- API reference
def routes_index(spec: dict) -> str:
    areas: dict[str, list[tuple[str, str, str]]] = {}
    for path, item in spec["paths"].items():
        for method in METHODS:
            op = item.get(method)
            if not op:
                continue
            tag = (op.get("tags") or ["other"])[0]
            summary = " ".join(str(op.get("summary") or "").split())
            areas.setdefault(tag, []).append((method.upper(), path, summary))
    version = spec["info"]["version"]
    lines = [
        "# API reference",
        "",
        f"Control plane REST API v1, contract version {version}. Generated from "
        "[`docs/contracts/rest-api-v1.yaml`](../contracts/rest-api-v1.yaml). Do not edit by hand: "
        "run `python scripts/docs_tools.py build-api`.",
        "",
        "- Full reference with schemas: [index.html](index.html) (static page, open it in a browser).",
        "- Every route is tenant-scoped. The tenant comes from the credential only. Another tenant's resource "
        "returns 404. A suspended tenant gets 403 on every non-GET method.",
        "",
    ]
    for tag in sorted(areas):
        lines += [f"## {tag}", "", "| Method | Path | Summary |", "|---|---|---|"]
        for method, path, summary in sorted(areas[tag], key=lambda r: (r[1], r[0])):
            lines.append(f"| {method} | `{path}` | {summary.replace('|', '/')} |")
        lines.append("")
    return "\n".join(lines) + "\n" + notice_markdown()


def build_html(dest: Path) -> None:
    npx = shutil.which("npx")
    if not npx:
        raise SystemExit("npx not found; install Node.js 20 or later")
    cmd = [npx, "--yes", "--cache", "/tmp/dpe-npm-cache", REDOCLY, "build-docs", str(SPEC), "-o", str(dest)]
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    if result.returncode != 0:
        raise SystemExit(f"redocly failed:\n{result.stdout}\n{result.stderr}")


def build_api() -> None:
    API_DIR.mkdir(parents=True, exist_ok=True)
    (API_DIR / "README.md").write_text(routes_index(load_spec()), encoding="utf-8")
    build_html(API_DIR / "index.html")
    print("wrote docs/api/README.md and docs/api/index.html")


def check_api() -> int:
    problems = []
    with tempfile.TemporaryDirectory() as tmp:
        html = Path(tmp) / "index.html"
        build_html(html)
        readme = API_DIR / "README.md"
        if not readme.exists() or readme.read_text(encoding="utf-8") != routes_index(load_spec()):
            problems.append("docs/api/README.md is out of date")
        current = API_DIR / "index.html"
        if not current.exists() or current.read_bytes() != html.read_bytes():
            problems.append("docs/api/index.html is out of date")
    for p in problems:
        print(p)
    if problems:
        print("run: python scripts/docs_tools.py build-api")
    return 1 if problems else 0


# ---------------------------------------------------------------- footers
def accepted_footers() -> list[str]:
    return [notice_markdown(y) for y in range(FIRST_YEAR, datetime.now(timezone.utc).year + 1)]


def has_footer(text: str) -> bool:
    return any(text.endswith(f) for f in accepted_footers())


def write_footers() -> None:
    footer = notice_markdown()
    for rel in DOCS_INDEXES:
        path = ROOT / rel
        text = path.read_text(encoding="utf-8")
        # Drop an existing footer (the "---" rule plus the italic notice line), then append the current one.
        text = re.sub(r"\n*---\s*\n+\*DPE \(Data Platforms Engine\)\. Copyright[^\n]*\*\s*$", "", text).rstrip("\n")
        path.write_text(text + "\n\n" + footer, encoding="utf-8")
        print(f"footer written: {rel}")


def missing_footers() -> list[str]:
    return [r for r in DOCS_INDEXES if not (ROOT / r).exists() or not has_footer((ROOT / r).read_text("utf-8"))]


# ---------------------------------------------------------------- accuracy checks
def _norm(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "{}", path.rstrip("/"))


def spec_paths(spec: dict | None = None) -> set[str]:
    return {_norm(p) for p in (spec or load_spec())["paths"]}


def env_settings() -> set[str]:
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    return set(re.findall(r"^[#\s]*([A-Z][A-Z0-9_]*)=", text, flags=re.M))


def doc_files() -> list[Path]:
    files: list[Path] = []
    for tree in CHECKED_TREES:
        files += sorted((ROOT / tree).rglob("*.md"))
    return files


def route_roots(spec: dict | None = None) -> set[str]:
    return {p.split("/")[1] for p in spec_paths(spec)}


def route_mentions(text: str, roots: set[str]) -> set[str]:
    """Route paths named in inline code spans: a span starting with `/<known root>` or `METHOD /path`."""
    found: set[str] = set()
    for span in re.findall(r"`([^`\n]+)`", text):
        m = re.match(r"^(?:(?:GET|PUT|POST|DELETE|PATCH)\s+)?(/[A-Za-z0-9_{}\-./]*)", span)
        if not m:
            continue
        path = m.group(1)
        if path.split("/")[1] in roots:
            found.add(path)
    return found


def route_exists(path: str, known: set[str]) -> bool:
    norm = _norm(re.sub(r"/\.\.\.$", "", path.rstrip(".")))
    if norm in known:
        return True
    # A prefix on a segment boundary names an area (for example `/v1/auth`), allowed when real routes live under it.
    return any(k.startswith(norm + "/") for k in known)


def bad_routes() -> list[str]:
    spec = load_spec()
    known, roots = spec_paths(spec), route_roots(spec)
    out = []
    for f in doc_files():
        for path in sorted(route_mentions(f.read_text("utf-8"), roots)):
            if not route_exists(path, known):
                out.append(f"{f.relative_to(ROOT)}: route not in rest-api-v1.yaml: {path}")
    return out


def bad_settings() -> list[str]:
    known = env_settings()
    out = []
    for f in doc_files():
        for name in sorted(set(re.findall(r"\bDPE_[A-Z0-9_]*[A-Z0-9]\b", f.read_text("utf-8")))):
            if name not in known:
                out.append(f"{f.relative_to(ROOT)}: setting not in .env.example: {name}")
    return out


def check() -> int:
    problems = [f"docs index lacks the copyright footer: {r}" for r in missing_footers()]
    problems += bad_routes() + bad_settings()
    for p in problems:
        print(p)
    if not problems:
        print("docs checks passed")
    return 1 if problems else 0


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "check"
    if cmd == "build-api":
        build_api()
        return 0
    if cmd == "check-api":
        return check_api()
    if cmd == "footers":
        write_footers()
        return 0
    if cmd == "check":
        return check()
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
