from __future__ import annotations

import json

from incident_helpers import BACKEND, open_incident, register


def _channel(world, tenant: str = "a", name: str | None = None, **extra):
    name = name or f"dpe/tenants/{world.tenant_ids[tenant]}/slack"
    body = {"kind": "slack", "name": "ops", "secret_ref": {"backend": BACKEND, "name": name,
                                                           "scope": world.tenant_ids[tenant]},
            "config": {"channel": "#ops"}, "events": ["incident.opened"], **extra}
    return world.client.post("/v1/notification-channels", json=body, headers=world.headers(tenant))


def test_channel_create_list_delete_never_returns_a_secret(world) -> None:
    value = world.backend.add(f"dpe/tenants/{world.tenant_ids['a']}/slack")
    created = _channel(world)
    assert created.status_code == 201
    listed = world.client.get("/v1/notification-channels", headers=world.headers("a"))
    assert listed.status_code == 200 and len(listed.json()) == 1
    assert value not in created.text and value not in listed.text
    assert world.client.delete(f"/v1/notification-channels/{created.json()['id']}",
                               headers=world.headers("a")).status_code == 204
    events = world.repo.for_tenant(_ctx(world)).audit.list()
    assert any(e.action == "notification_channel.created" for e in events)
    assert value not in json.dumps([e.model_dump(mode="json") for e in events])


def _ctx(world, tenant: str = "a"):
    from incident_helpers import admin_ctx
    return admin_ctx(world, tenant)


def test_channel_is_admin_only_and_scope_checked(world) -> None:
    assert _channel(world).status_code == 201
    builder = world.client.post("/v1/notification-channels", headers=world.headers("a", "builder"), json={
        "kind": "slack", "name": "x", "secret_ref": {"backend": BACKEND, "name": f"dpe/tenants/{world.tenant_ids['a']}/n", "scope": world.tenant_ids["a"]}})
    assert builder.status_code == 403
    foreign = world.client.post("/v1/notification-channels", headers=world.headers("a"), json={
        "kind": "slack", "name": "x", "secret_ref": {"backend": BACKEND, "name": "n", "scope": world.tenant_ids["b"]}})
    assert foreign.status_code == 403
    mismatch = _channel(world, tenant_id=world.tenant_ids["b"])
    assert mismatch.status_code == 403


def test_plaintext_secret_in_config_is_rejected(world) -> None:
    resp = _channel(world, config={"api_key": "plain-value-123"})
    assert resp.status_code == 422
    assert "plain-value-123" not in resp.text


def test_unknown_event_and_unknown_field_are_rejected(world) -> None:
    assert _channel(world, events=["something.else"]).status_code == 422
    assert _channel(world, token="x").status_code == 422


def test_sender_receives_scrubbed_message_for_subscribed_channel(world) -> None:
    target = world.backend.add(f"dpe/tenants/{world.tenant_ids['a']}/slack")
    assert _channel(world).status_code == 201
    other = _channel(world, name=f"dpe/tenants/{world.tenant_ids['a']}/pager", events=["access_review.due"])
    assert other.status_code == 201
    reg, key = register(world, world.backend)
    open_incident(world, reg, key, title=f"Saturated, key={target}")
    assert len(world.sender.sent) == 1
    sent = world.sender.sent[0]
    assert sent["message"]["event"] == "incident.opened"
    assert target not in json.dumps(sent["message"])


def test_failed_send_is_audited_and_does_not_fail_the_request(world) -> None:
    target = world.backend.add(f"dpe/tenants/{world.tenant_ids['a']}/slack")
    assert _channel(world).status_code == 201
    world.sender.fail = True
    reg, key = register(world, world.backend)
    open_incident(world, reg, key)
    events = world.repo.for_tenant(_ctx(world)).audit.list()
    failed = [e for e in events if e.action == "notification.failed"]
    assert len(failed) == 1
    assert target not in json.dumps(failed[0].model_dump(mode="json"))


def test_unresolvable_channel_secret_is_audited_not_raised(world) -> None:
    assert _channel(world, name=f"dpe/tenants/{world.tenant_ids['a']}/missing").status_code == 201
    reg, key = register(world, world.backend)
    open_incident(world, reg, key)
    events = world.repo.for_tenant(_ctx(world)).audit.list()
    assert [e.action for e in events if e.action == "notification.failed"] == ["notification.failed"]
