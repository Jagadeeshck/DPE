import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from check_tf_tags import main, missing_tags  # noqa: E402

FULL = 'resource "x" "y" {\n tags = { dpe_tenant = "a", dpe_project = "b", dpe_environment = "c" }\n}\n'


def test_complete_tags_pass():
    assert missing_tags(FULL) == []


def test_missing_tag_reported():
    text = 'resource "x" "y" {\n tags = { dpe_tenant = "a" }\n}'
    assert missing_tags(text) == ["dpe_project", "dpe_environment"]


def test_no_resources_ignored():
    assert missing_tags('variable "v" {}') == []


def test_main_exit_codes(tmp_path):
    ok, bad = tmp_path / "ok.tf", tmp_path / "bad.tf"
    ok.write_text(FULL)
    bad.write_text('resource "x" "y" {}')
    assert main([str(ok)]) == 0
    assert main([str(bad)]) == 1
