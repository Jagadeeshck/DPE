from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "properties"))
from core_support import PUBLIC_AUTH_ROUTES, iter_api_routes, route_permissions  # noqa: E402

from dpe_api.app import create_app  # noqa: E402


def test_only_the_credential_bearing_auth_routes_have_no_permission_guard():
    unguarded = set()
    for path, route in iter_api_routes(create_app().routes):
        if not path.startswith("/v1/auth"):
            continue
        for method in route.methods - {"HEAD", "OPTIONS"}:
            if not route_permissions(route.dependant):
                unguarded.add((method, path))
    assert unguarded == set(PUBLIC_AUTH_ROUTES)
