"""Contract conformance: the control plane serves exactly the operations documented in rest-api-v1.yaml.

Operations are compared per method and path, with path parameter names normalised (``{id}`` and ``{user_id}`` match).
"""
from __future__ import annotations

import re
import sys
import warnings
from pathlib import Path

import yaml

warnings.filterwarnings("ignore")
import dpe_api  # noqa: E402,F401  (registers dpe_api.app)

CONTRACT = Path(__file__).resolve().parents[2] / "docs" / "contracts" / "rest-api-v1.yaml"
METHODS = ("get", "post", "put", "patch", "delete")

# Served /v1 operations that are intentionally not in the contract, as "METHOD /normalised/path" with the reason.
# Keep this empty unless there is a reason that is written next to the entry.
UNDOCUMENTED_ALLOWED: dict[str, str] = {}


def _normalise(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


def _served() -> set[str]:
    app = sys.modules["dpe_api.app"].create_app()
    return {f"{method.upper()} {_normalise(path)}"
            for path, ops in app.openapi()["paths"].items() for method in ops if method in METHODS}


def _documented() -> dict[str, str]:
    spec = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    return {f"{method.upper()} {_normalise(path)}": f"{method.upper()} {path}"
            for path, ops in spec["paths"].items() for method in ops if method in METHODS}


def test_every_contract_operation_is_served() -> None:
    served, documented = _served(), _documented()
    missing = sorted(label for key, label in documented.items() if key not in served)
    assert not missing, "documented but not served:\n" + "\n".join(missing)


def test_every_served_v1_operation_is_in_the_contract() -> None:
    served, documented = _served(), _documented()
    extra = sorted(key for key in served
                   if key.split(" ", 1)[1].startswith("/v1") and key not in documented
                   and key not in UNDOCUMENTED_ALLOWED)
    assert not extra, "served but not in the contract:\n" + "\n".join(extra)
