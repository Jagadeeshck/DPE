from fastapi.testclient import TestClient

from dpe_api.app import create_app
from dpe_api.dependencies import get_runner, get_store
from dpe_api.models import JobStatus
from dpe_api.store import InMemoryStore


def _valid_config() -> dict:
    return {
        'cloud_provider': 'aws',
        'data_platforms': {'kafka': True},
        'configuration_management': 'scripts',
        'aws': {'rdbms_password': {'value_from_env': 'DPE_RDBMS_PASSWORD'}},
    }


def _client(monkeypatch, users=None, token=None, allow_dev=False):
    if users is not None:
        monkeypatch.setenv('DPE_API_USERS', users)
    else:
        monkeypatch.delenv('DPE_API_USERS', raising=False)
    if token is not None:
        monkeypatch.setenv('DPE_API_TOKEN', token)
    else:
        monkeypatch.delenv('DPE_API_TOKEN', raising=False)
    if allow_dev:
        monkeypatch.setenv('DPE_API_ALLOW_UNAUTHENTICATED_DEV', 'true')
    else:
        monkeypatch.delenv('DPE_API_ALLOW_UNAUTHENTICATED_DEV', raising=False)

    app = create_app()
    store = InMemoryStore()

    def fake_runner(config_path: str, working_dir: str, plan_only: bool):
        return {'outputs': {'plan_only': plan_only}}

    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_runner] = lambda: fake_runner
    return TestClient(app), store


def test_auth_enforcement_and_dev_mode(monkeypatch):
    client, _ = _client(monkeypatch, token='admin-token')
    assert client.get('/health').status_code == 200
    assert client.get('/projects/missing').status_code == 401
    assert client.get('/projects/missing', headers={'Authorization': 'Bearer nope'}).status_code == 401

    dev_client, _ = _client(monkeypatch, token=None, allow_dev=True)
    assert dev_client.post('/projects', json={'name': 'dev'}).status_code == 200


def test_roles_and_actor_audit(monkeypatch):
    users = '{"viewer-token":{"username":"viewer","role":"viewer"},"builder-token":{"username":"builder","role":"builder"},"approver-token":{"username":"approver","role":"approver"},"admin-token":{"username":"admin","role":"admin"}}'
    client, store = _client(monkeypatch, users=users, token=None)
    admin_h = {'Authorization': 'Bearer admin-token'}
    viewer_h = {'Authorization': 'Bearer viewer-token'}
    builder_h = {'Authorization': 'Bearer builder-token'}
    approver_h = {'Authorization': 'Bearer approver-token'}

    project_id = client.post('/projects', json={'name': 'demo'}, headers=builder_h).json()['id']
    assert client.get(f'/projects/{project_id}', headers=viewer_h).status_code == 200
    assert client.post('/projects', json={'name': 'x'}, headers=viewer_h).status_code == 403
    assert client.post('/deployments/plan', json={'project_id': project_id, 'config': _valid_config()}, headers=viewer_h).status_code == 403

    plan_id = client.post('/deployments/plan', json={'project_id': project_id, 'config': _valid_config()}, headers=builder_h).json()['id']
    store.update_deployment_status(plan_id, JobStatus.succeeded)

    assert client.post(f'/deployments/{plan_id}/approve', headers=builder_h).status_code == 403
    assert client.post('/deployments/apply', json={'project_id': project_id, 'config': _valid_config(), 'plan_deployment_id': plan_id}, headers=builder_h).status_code == 403

    assert client.post(f'/deployments/{plan_id}/approve', headers=approver_h).status_code == 200
    approval = store.get_approval_for_deployment(plan_id)
    assert approval is not None
    assert approval.decided_by == 'approver'
    assert client.post('/deployments/apply', json={'project_id': project_id, 'config': _valid_config(), 'plan_deployment_id': plan_id}, headers=approver_h).status_code == 403

    apply_response = client.post('/deployments/apply', json={'project_id': project_id, 'config': _valid_config(), 'plan_deployment_id': plan_id}, headers=admin_h)
    assert apply_response.status_code == 200
    apply_run = store.get_deployment_run(apply_response.json()['id'])
    assert apply_run is not None
    assert apply_run.requested_by == 'admin'
