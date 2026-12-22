import json
from pathlib import Path

import pytest

BRANDING = Path(__file__).resolve().parents[1] / "branding"


def _luminance(hex_color: str) -> float:
    rgb = [int(hex_color.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


TOKENS = json.loads((BRANDING / "tokens.json").read_text())


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_text_and_status_colors_meet_wcag_aa(theme):
    t = TOKENS["themes"][theme]
    foregrounds = {"text": t["text"], "textMuted": t["textMuted"], "brand": t["brand"], **t["status"]}
    for background in ("bg", "surface"):
        for name, color in foregrounds.items():
            ratio = _contrast(color, t[background])
            assert ratio >= 4.5, f"{theme} {name} on {background}: {ratio:.2f}"


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_on_brand_text_is_readable(theme):
    t = TOKENS["themes"][theme]
    assert _contrast(t["onBrand"], t["brand"]) >= 4.5


def test_branding_assets_exist_and_name_owner():
    for name in ("logo-kjc-infotech-light.svg", "logo-kjc-infotech-dark.svg", "favicon.svg"):
        svg = (BRANDING / name).read_text()
        assert "<title" in svg and "KJC InfoTech" in svg
    assert TOKENS["owner"] == "KJC InfoTech Limited"
