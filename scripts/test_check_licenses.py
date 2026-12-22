import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from check_licenses import expression_allowed, main, scan_npm, scan_python, violations  # noqa: E402


def test_allowed_licenses_pass():
    pkgs = [
        ("a", "MIT"),
        ("b", "BSD-3-Clause"),
        ("c", "Apache-2.0"),
        ("d", "ISC"),
        ("e", "MPL-2.0"),
        ("f", "PSF-2.0"),
        ("g", "LicenseRef-Proprietary"),
        ("h", "MIT License"),
        ("i", "Apache-2.0 OR GPL-3.0-only"),
    ]
    assert violations(pkgs) == []


def test_injected_disallowed_license_fails():
    assert violations([("evil", "GPL-3.0-only"), ("ok", "MIT")]) == [("evil", "GPL-3.0-only")]
    assert violations([("agpl", "AGPL-3.0-or-later")]) == [("agpl", "AGPL-3.0-or-later")]
    assert violations([("mixed", "MIT AND GPL-2.0-only")]) != []
    assert violations([("none", "UNKNOWN")]) != []
    assert not expression_allowed("")


def test_dev_tool_exception_is_explicit():
    assert violations([("ansible-lint", "GPL-3.0-only")]) == []
    assert violations([("ansible-lint", "GPL-3.0-only")], exceptions={}) != []


def test_current_python_dependencies_pass():
    assert violations(scan_python()) == []
    assert main(["--python"]) == 0


def test_npm_scan_flags_disallowed(tmp_path):
    pkg = tmp_path / "frontend" / "node_modules" / "bad"
    pkg.mkdir(parents=True)
    (pkg / "package.json").write_text(json.dumps({"name": "bad", "license": "GPL-3.0"}))
    assert violations(scan_npm(tmp_path)) == [("bad", "GPL-3.0")]


def test_caniuse_lite_exception_is_explicit_and_narrow():
    assert violations([("caniuse-lite", "CC-BY-4.0")]) == []
    assert violations([("caniuse-lite", "CC-BY-4.0")], exceptions={}) != []
    assert violations([("other-data", "CC-BY-4.0")]) == [("other-data", "CC-BY-4.0")]
