import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import docs_tools as dt  # noqa: E402


def test_every_docs_index_has_the_copyright_footer():
    assert dt.missing_footers() == []


def test_footer_check_fails_without_footer():
    assert not dt.has_footer("# Title\n\nbody\n")
    assert dt.has_footer("# Title\n\n" + dt.notice_markdown())


def test_footer_never_calls_dpe_open_source():
    text = dt.notice_markdown().lower()
    assert "open source" not in text and "open-source" not in text


def test_routes_named_in_docs_exist_in_openapi():
    assert dt.bad_routes() == []


def test_route_check_detects_unknown_route():
    known = dt.spec_paths()
    assert dt.route_exists("/v1/projects/{id}", known) or dt.route_exists("/v1/me", known)
    assert not dt.route_exists("/v1/not-a-route", known)
    assert dt.route_mentions("Call `POST /v1/not-a-route` now", dt.route_roots()) == {"/v1/not-a-route"}


def test_settings_named_in_docs_exist_in_env_example():
    assert dt.bad_settings() == []


def test_docs_checks_script_exits_zero():
    result = subprocess.run([sys.executable, str(Path(dt.ROOT) / "scripts" / "docs_tools.py"), "check"],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout


def test_api_index_lists_every_spec_route():
    text = (dt.API_DIR / "README.md").read_text(encoding="utf-8")
    for path in dt.load_spec()["paths"]:
        assert f"`{path}`" in text
    assert (dt.API_DIR / "index.html").exists()
