from pathlib import Path

from fastapi.testclient import TestClient

from dpe_api.app import create_app
from dpe_api.audit import create_audit_event
from dpe_api.models import AuditEventType
from dpe_api.dependencies import get_runner, get_store
from dpe_api.models import JobStatus
from dpe_api.store import FileStore, InMemoryStore


def _valid_config() -> dict:
    return {
        "cloud_provider": "aws",
        "environment_type": "dev",
        "data_platforms": {"kafka": True},
        "configuration_management": "scripts",
        "aws": {"rdbms_password": {"value_from_env": "DPE_RDBMS_PASSWORD"}, "vpc_id": "vpc-placeholder"},
    }


def _client(store, headers):
    app = create_app()

    def fake_runner(config_path: str, working_dir: str, plan_only: bool):
        return {"outputs": {"plan_only": plan_only}}

    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_runner] = lambda: fake_runner
    c = TestClient(app)
    c.headers.update(headers)
    return c


def test_policy_endpoint_and_audit_event(auth_headers):
    store = InMemoryStore()
    c = _client(store, auth_headers)
    r = c.post('/policies/evaluate', json={"config": {"data_platforms": {"db": {"api_token": "abc"}}}, "action": "plan"})
    assert r.status_code == 200
    assert r.json()["allowed"] is False
    assert store.list_audit_events()[-1].event_type.value == "policy_evaluated"


def test_plan_apply_approval_rejection_and_audit_filters(auth_headers):
    store = InMemoryStore()
    c = _client(store, auth_headers)
    p = c.post('/projects', json={'name': 'audit-demo', 'description': ''}).json()
    bad = _valid_config()
    bad["data_platforms"] = {"db": {"password": "plaintext"}}
    assert c.post('/deployments/plan', json={"project_id": p["id"], "config": bad}).status_code == 409

    plan_id = c.post('/deployments/plan', json={'project_id': p['id'], 'config': _valid_config()}).json()['id']
    store.update_deployment_status(plan_id, JobStatus.succeeded)
    c.post(f'/deployments/{plan_id}/approve', json={})
    c.post(f'/deployments/{plan_id}/reject', json={})
    c.post('/deployments/apply', json={'project_id': p['id'], 'config': _valid_config(), 'plan_deployment_id': plan_id})

    events = c.get('/audit/events', params={"project_id": p["id"]}).json()["events"]
    assert events
    dep_events = c.get('/audit/events', params={"deployment_id": plan_id}).json()["events"]
    assert any(e["event_type"] == "deployment_approved" for e in dep_events)


def test_audit_redaction_and_reload(tmp_path: Path, auth_headers):
    state_path = tmp_path / "state.json"
    store = FileStore(str(state_path))
    c = _client(store, auth_headers)
    p = c.post('/projects', json={'name': 'redact-demo', 'description': ''}).json()
    create_audit_event(store, AuditEventType.policy_evaluated, "manual", metadata={"token": "super-secret", "nested": {"password": "123"}})
    raw = store.list_audit_events()[-1]
    assert raw.metadata["token"] == "[REDACTED]"
    assert raw.metadata["nested"]["password"] == "[REDACTED]"

    loaded = FileStore(str(state_path))
    assert loaded.get_project(p['id']) is not None
    assert loaded.list_audit_events()
