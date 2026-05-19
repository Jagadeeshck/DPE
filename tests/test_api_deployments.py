from pathlib import Path

from fastapi.testclient import TestClient

from dpe_api.app import create_app
from dpe_api.dependencies import get_runner, get_store
from dpe_api.models import JobStatus
from dpe_api.store import FileStore, InMemoryStore


def _valid_config() -> dict:
    return {
        'cloud_provider': 'aws',
        'data_platforms': {'kafka': True},
        'configuration_management': 'scripts',
        'aws': {'rdbms_password': {'value_from_env': 'DPE_RDBMS_PASSWORD'}},
    }


def _client(store, headers):
    app = create_app()

    def fake_runner(config_path: str, working_dir: str, plan_only: bool):
        return {'outputs': {'plan_only': plan_only}}

    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_runner] = lambda: fake_runner
    client = TestClient(app)
    client.headers.update(headers)
    return client


def test_plan_creates_pending_approval(auth_headers) -> None:
    store = InMemoryStore()
    client = _client(store, auth_headers)
    p = client.post('/projects', json={'name': 'demo', 'description': ''}).json()
    response = client.post('/deployments/plan', json={'project_id': p['id'], 'config': _valid_config()})
    rid = response.json()['id']
    deployment = client.get(f'/deployments/{rid}').json()['deployment']
    assert deployment['approval_id']
    assert store.get_approval(deployment['approval_id']) is not None


def test_apply_requires_approved_plan(auth_headers) -> None:
    store = InMemoryStore()
    client = _client(store, auth_headers)
    p = client.post('/projects', json={'name': 'demo2', 'description': ''}).json()
    cfg = _valid_config()
    assert client.post('/deployments/apply', json={'project_id': p['id'], 'config': cfg}).status_code == 400
    assert client.post('/deployments/apply', json={'project_id': p['id'], 'config': cfg, 'plan_deployment_id': 'missing'}).status_code == 400

    plan_id = client.post('/deployments/plan', json={'project_id': p['id'], 'config': cfg}).json()['id']
    store.update_deployment_status(plan_id, JobStatus.failed)
    assert client.post('/deployments/apply', json={'project_id': p['id'], 'config': cfg, 'plan_deployment_id': plan_id}).status_code == 409


def test_pending_or_rejected_plan_blocks_and_approved_allows(auth_headers) -> None:
    store = InMemoryStore()
    client = _client(store, auth_headers)
    p = client.post('/projects', json={'name': 'demo3', 'description': ''}).json()
    cfg = _valid_config()
    plan_id = client.post('/deployments/plan', json={'project_id': p['id'], 'config': cfg}).json()['id']
    store.update_deployment_status(plan_id, JobStatus.succeeded)

    assert client.post('/deployments/apply', json={'project_id': p['id'], 'config': cfg, 'plan_deployment_id': plan_id}).status_code == 409
    client.post(f'/deployments/{plan_id}/reject', json={'decided_by': 'qa', 'comment': 'no'})
    assert client.post('/deployments/apply', json={'project_id': p['id'], 'config': cfg, 'plan_deployment_id': plan_id}).status_code == 409
    client.post(f'/deployments/{plan_id}/approve', json={'decided_by': 'qa', 'comment': 'ok'})
    resp = client.post('/deployments/apply', json={'project_id': p['id'], 'config': cfg, 'plan_deployment_id': plan_id})
    assert resp.status_code == 200


def test_persistent_store_reload_and_redaction(tmp_path: Path, auth_headers) -> None:
    state_path = tmp_path / 'state.json'
    store = FileStore(str(state_path))
    client = _client(store, auth_headers)
    p = client.post('/projects', json={'name': 'demo4', 'description': ''}).json()
    cfg = _valid_config()
    cfg['aws']['access_key'] = 'SECRET123'
    plan_id = client.post('/deployments/plan', json={'project_id': p['id'], 'config': cfg}).json()['id']
    deployment = client.get(f'/deployments/{plan_id}').json()['deployment']
    assert deployment['config']['aws']['access_key'] == '[REDACTED]'

    loaded = FileStore(str(state_path))
    assert loaded.get_project(p['id']) is not None
    assert loaded.get_deployment_run(plan_id) is not None
    assert loaded.get_approval_for_deployment(plan_id) is not None


def test_logs_response_redacts_sensitive_values(auth_headers) -> None:
    store = InMemoryStore()
    client = _client(store, auth_headers)
    p = client.post('/projects', json={'name': 'demo5', 'description': ''}).json()
    plan_id = client.post('/deployments/plan', json={'project_id': p['id'], 'config': _valid_config()}).json()['id']
    store.append_deployment_log(plan_id, "token=abc123")
    logs = client.get(f'/deployments/{plan_id}/logs').json()['logs']
    assert '[REDACTED]' in logs
