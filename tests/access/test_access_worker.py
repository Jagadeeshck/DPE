"""Hardening wave 2: connector work runs only on the worker; production default; agent guard; rejection notices."""
from __future__ import annotations

import pytest

from access_world import World
from dpe.tenancy import ActorType, Role, TenantContext, TenantStatus
from dpe_api.access.service import WORKER_USER, AccessError, AccessService, is_production
from dpe_store.models_ext import ConnectorIntegration


def _ctx(world: World, tenant: str, user: str | None = None, role: Role = Role.admin) -> TenantContext:
    return TenantContext(world.tenant_ids[tenant], user or f"{tenant}-admin", role)


def _actions(world: World, tenant: str = "a") -> list[str]:
    return [e.action for e in world.repo.for_tenant(_ctx(world, tenant)).audit.list()]


def _count_builds(world: World) -> list[str]:
    calls: list[str] = []
    original = world.provider.build

    def spy(platform_id, config):
        calls.append(platform_id)
        return original(platform_id, config)
    world.provider.build = spy  # type: ignore[method-assign]
    return calls


def test_api_paths_never_build_a_connector_and_the_worker_does(world: World) -> None:
    builds = _count_builds(world)
    world.configure()
    request_id = world.submit().json()["id"]
    assert world.post_approve(request_id).status_code == 200
    assert world.get_request(request_id)["state"] == "approved"  # the API did not grant
    assert world.platform.executed == [] and builds == []
    assert world.client.get("/v1/connectors", headers=world.headers("a")).status_code == 200
    world.tick()
    assert world.get_request(request_id)["state"] == "active" and builds == ["snowflake"]
    builds.clear()
    assert world.client.post(f"/v1/access-requests/{request_id}/revoke",
                             headers=world.headers("a", "builder")).status_code == 200
    assert builds == []
    world.tick()
    assert world.get_request(request_id)["state"] == "revoked" and builds == ["snowflake"]


def test_approved_request_is_granted_on_a_later_tick_after_connector_unavailable(world: World) -> None:
    secret = world.configure()
    request_id = world.submit().json()["id"]
    world.backend.values.clear()
    world.post_approve(request_id)
    world.tick()
    assert world.get_request(request_id)["state"] == "approved"
    assert "access_request.grant_unavailable" in _actions(world)
    world.backend.values[world.secret_ref("a")["name"]] = secret or "x"
    world.tick()
    assert world.get_request(request_id)["state"] == "active"


def test_suspended_tenant_grants_are_revoked_by_the_worker_with_an_audit_event(world: World) -> None:
    world.configure()
    before = world.platform.snapshot()
    request_id, grant_id = world.active_grant(duration="P1D")
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], TenantStatus.suspended)
    world.tick()
    assert world.platform.snapshot() != before  # not expired yet, nothing removed
    world.clock.advance(days=2)
    pending = world.repo.for_tenant(_ctx(world, "a")).access_requests.list("approved")
    assert pending == []
    world.tick()
    assert world.platform.snapshot() == before
    events = [e for e in world.repo.for_tenant(_ctx(world, "a")).audit.list("access_grant", grant_id)
              if e.action == "access_grant.suspended_revoked"]
    assert len(events) == 1 and events[0].actor_id == WORKER_USER and events[0].actor_type == ActorType.system
    assert events[0].metadata["decision"] == "expired"
    world.tick()  # idempotent: no second event, and the suspended tenant's rows are never written
    again = [e for e in world.repo.for_tenant(_ctx(world, "a")).audit.list("access_grant", grant_id)
             if e.action == "access_grant.suspended_revoked"]
    assert len(again) == 1 and world.get_request(request_id)["state"] == "active"


def test_suspended_tenant_does_not_get_other_writes_from_the_worker(world: World) -> None:
    world.configure()
    request_id = world.submit().json()["id"]
    world.post_approve(request_id)
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], TenantStatus.suspended)
    world.tick()
    assert world.get_request(request_id)["state"] == "approved" and world.platform.executed == []


def test_missing_production_boolean_is_422_and_unset_stored_flag_is_production(world: World) -> None:
    ref = world.secret_ref("a")
    world.backend.add(ref["name"])
    for config in ({"account": "x", "admin_user": "u"}, {"account": "x", "admin_user": "u", "production": None},
                   {"account": "x", "admin_user": "u", "production": "false"}):
        resp = world.client.put("/v1/integrations/connectors/snowflake", headers=world.headers("a"),
                                json={"admin_ref": ref, "config": config})
        assert resp.status_code == 422, config
    assert world.client.put("/v1/integrations/connectors/snowflake", headers=world.headers("a"),
                            json={"admin_ref": ref, "config": {"account": "x", "admin_user": "u",
                                                               "production": False}}).status_code == 200


@pytest.mark.parametrize("flag,expected", [(None, True), (True, True), (False, False)])
def test_is_production_only_false_when_explicitly_false(world: World, flag, expected) -> None:
    config = {"account": "x"} if flag is None else {"account": "x", "production": flag}
    integration = ConnectorIntegration.model_construct(config=config)
    assert is_production(integration) is expected
    assert is_production(None) is False


def test_stored_integration_without_flag_blocks_write_requests(world: World) -> None:
    ref = world.secret_ref("a")
    world.backend.add(ref["name"])
    from dpe_store.models import SecretRef
    world.repo.for_tenant(_ctx(world, "a")).connector_integrations.put(
        "snowflake", SecretRef(**ref), {"account": "x", "admin_user": "u", "auth_method": "key_pair"})
    resp = world.submit(mode="write")
    assert resp.status_code == 409 and resp.json()["detail"]["rule_id"] == "ACCESS_WRITE_PRODUCTION"


def _service(world: World) -> AccessService:
    return world.worker_tasks().access


def test_an_agent_actor_cannot_decide_an_access_request(world: World) -> None:
    world.configure()
    request_id = world.submit().json()["id"]
    agent = TenantContext(world.tenant_ids["a"], "agent-1", Role.admin, TenantStatus.active, ActorType.agent)
    for decision in ("approved", "rejected"):
        with pytest.raises(AccessError) as caught:
            _service(world).decide(agent, request_id, decision)  # type: ignore[arg-type]
        assert caught.value.status == 403 and caught.value.code == "agents_cannot_approve"
    assert world.get_request(request_id)["state"] == "pending_approval"


def test_rejection_creates_a_notice_only_the_requester_can_read(world: World) -> None:
    world.configure()
    request_id = world.submit(role="builder").json()["id"]
    resp = world.client.post(f"/v1/access-requests/{request_id}/reject", headers=world.headers("a", "approver"),
                             json={"comment": "scope too wide"})
    assert resp.status_code == 200 and resp.json()["state"] == "rejected"
    notices = world.client.get("/v1/access-notices", headers=world.headers("a", "builder")).json()
    assert len(notices) == 1 and notices[0]["request_id"] == request_id and notices[0]["kind"] == "rejected"
    assert notices[0]["message"] == "scope too wide" and notices[0]["read_at"] is None
    notice_id = notices[0]["id"]
    for tenant, role in (("a", "approver"), ("a", "admin"), ("b", "admin")):
        assert world.client.get("/v1/access-notices", headers=world.headers(tenant, role)).json() == []
        assert world.client.post(f"/v1/access-notices/{notice_id}/read",
                                 headers=world.headers(tenant, role)).status_code == 404
    mismatch = world.client.post(f"/v1/access-notices/{notice_id}/read", headers=world.headers("a", "builder"),
                                 json={"tenant_id": world.tenant_ids["b"]})
    assert mismatch.status_code == 403
    read = world.client.post(f"/v1/access-notices/{notice_id}/read", headers=world.headers("a", "builder"))
    assert read.status_code == 200 and read.json()["read_at"] is not None
    assert world.client.get("/v1/access-notices?unread_only=true", headers=world.headers("a", "builder")).json() == []


def test_suspended_tenant_cannot_mark_a_notice_read(world: World) -> None:
    world.configure()
    request_id = world.submit().json()["id"]
    world.client.post(f"/v1/access-requests/{request_id}/reject", headers=world.headers("a", "approver"))
    notice_id = world.client.get("/v1/access-notices", headers=world.headers("a", "builder")).json()[0]["id"]
    world.repo.platform.tenants.set_status(world.tenant_ids["a"], TenantStatus.suspended)
    resp = world.client.post(f"/v1/access-notices/{notice_id}/read", headers=world.headers("a", "builder"))
    assert resp.status_code == 403
    assert world.client.get("/v1/access-notices", headers=world.headers("a", "builder")).status_code == 200
