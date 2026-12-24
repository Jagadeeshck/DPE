"""422 ``secret_name_not_in_tenant_namespace`` on the notification channel and DataObs registration routes."""
from __future__ import annotations

import pytest
from repo_world import world  # noqa: F401  (memory and PostgreSQL)

from dpe.tenancy import Role, TenantContext, TenantStatus

CODE = "secret_name_not_in_tenant_namespace"


def _ref(world, tenant: str, name: str, scope: str | None = None, backend: str = "aws-secretsmanager") -> dict:
    return {"backend": backend, "name": name, "scope": scope or world.tenant_ids[tenant]}


def _channel(world, secret_ref: dict, tenant: str = "a", role: str = "admin", **extra):
    body = {"kind": "slack", "name": "ops", "secret_ref": secret_ref, "config": {"channel": "#ops"},
            "events": ["incident.opened"], **extra}
    return world.client.post("/v1/notification-channels", json=body, headers=world.headers(tenant, role))


def _dataobs(world, secret_ref: dict, tenant: str = "a", role: str = "admin", **extra):
    return world.client.put("/v1/integrations/dataobs", json={"secret_ref": secret_ref, **extra},
                            headers=world.headers(tenant, role))


ROUTES = {"channel": _channel, "dataobs": _dataobs}


def _ctx(world, tenant: str = "a") -> TenantContext:
    return TenantContext(world.tenant_ids[tenant], f"{tenant}-admin", Role.admin, TenantStatus.active)


def _stored(world, route: str, tenant: str = "a") -> int:
    t = world.repo.for_tenant(_ctx(world, tenant))
    if route == "channel":
        return len(t.notification_channels.list())
    return 0 if t.dataobs_registrations.get() is None else 1


def _bad_names(world) -> list[str]:
    a, b = world.tenant_ids["a"], world.tenant_ids["b"]
    return [
        f"dpe/tenants/{b}/slack",                    # another tenant's namespace
        "slack-token",                                # bare name
        f"dpe/tenants/{a}/",                          # the prefix alone
        f"dpe/tenants/{a}/../{b}/slack",              # traversal into another tenant
        f"arn:aws:secretsmanager:eu-west-1:111122223333:secret:dpe/tenants/{a}/slack",  # an ARN
        f"DPE/TENANTS/{a}/slack",                     # other case
    ]


@pytest.mark.parametrize("route", ["channel", "dataobs"])
def test_a_name_outside_the_tenant_namespace_is_422_and_nothing_is_stored(world, route) -> None:
    for name in _bad_names(world):
        resp = ROUTES[route](world, _ref(world, "a", name))
        assert resp.status_code == 422, name
        detail = resp.json()["detail"]
        assert detail["code"] == CODE and detail["rule_id"] == CODE
        assert _stored(world, route) == 0 and _stored(world, route, "b") == 0


@pytest.mark.parametrize("route", ["channel", "dataobs"])
def test_a_name_under_the_tenants_prefix_is_accepted(world, route) -> None:
    resp = ROUTES[route](world, _ref(world, "a", f"dpe/tenants/{world.tenant_ids['a']}/hook"))
    assert resp.status_code in (200, 201), resp.text
    assert _stored(world, route) == 1 and _stored(world, route, "b") == 0


@pytest.mark.parametrize("route", ["channel", "dataobs"])
def test_a_reference_scoped_to_another_tenant_is_403_before_the_name_check(world, route) -> None:
    b = world.tenant_ids["b"]
    resp = ROUTES[route](world, _ref(world, "a", f"dpe/tenants/{b}/hook", scope=b))
    assert resp.status_code == 403 and resp.json()["detail"] == "tenant_mismatch"
    assert _stored(world, route) == 0 and _stored(world, route, "b") == 0


@pytest.mark.parametrize("route", ["channel", "dataobs"])
def test_a_body_tenant_that_differs_from_the_credential_is_403(world, route) -> None:
    ref = _ref(world, "a", f"dpe/tenants/{world.tenant_ids['a']}/hook")
    resp = ROUTES[route](world, ref, tenant_id=world.tenant_ids["b"])
    assert resp.status_code == 403 and _stored(world, route) == 0


@pytest.mark.parametrize("route", ["channel", "dataobs"])
def test_only_an_admin_may_register_and_a_suspended_tenant_cannot(world, route) -> None:
    ref = _ref(world, "a", f"dpe/tenants/{world.tenant_ids['a']}/hook")
    assert ROUTES[route](world, ref, role="builder").status_code == 403
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], TenantStatus.suspended)
    resp = ROUTES[route](world, ref)
    assert resp.status_code == 403 and resp.json()["detail"] == "tenant_suspended"
    assert _stored(world, route) == 0


def test_another_tenants_channel_is_a_404_to_read_and_delete(world) -> None:
    created = _channel(world, _ref(world, "a", f"dpe/tenants/{world.tenant_ids['a']}/slack"))
    assert created.status_code == 201
    channel_id = created.json()["id"]
    hb = world.headers("b")
    missing = world.client.delete("/v1/notification-channels/00000000-0000-0000-0000-000000000000", headers=hb)
    other = world.client.delete(f"/v1/notification-channels/{channel_id}", headers=hb)
    assert other.status_code == 404 and other.json() == missing.json()
    assert world.client.get("/v1/notification-channels", headers=hb).json() == []
    assert _stored(world, "channel") == 1
