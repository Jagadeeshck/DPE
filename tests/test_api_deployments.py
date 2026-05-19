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


def test_plan_creates_run_and_no_apply_called() -> None:
    app = create_app()
    store = InMemoryStore()
    calls: list[bool] = []

    def fake_runner(config_path: str, working_dir: str, plan_only: bool):
        calls.append(plan_only)
        return {'outputs': {}}

    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_runner] = lambda: fake_runner
    client = TestClient(app)

    p = client.post('/projects', json={'name': 'demo', 'description': ''}).json()
    response = client.post('/deployments/plan', json={'project_id': p['id'], 'config': _valid_config()})
    assert response.status_code == 200
    rid = response.json()['id']
    run = store.get_deployment_run(rid)
    assert run is not None
    assert run.action == 'plan'
    assert calls == [True]
    assert run.status in {JobStatus.running, JobStatus.succeeded}


def test_deployment_status_logs_and_redaction() -> None:
    app = create_app()
    store = InMemoryStore()

    def fake_runner(config_path: str, working_dir: str, plan_only: bool):
        return {'outputs': {'ok': True}}

    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_runner] = lambda: fake_runner
    client = TestClient(app)
    p = client.post('/projects', json={'name': 'demo2', 'description': ''}).json()

    cfg = _valid_config()
    cfg['aws']['access_key'] = 'SECRET123'

    resp = client.post('/deployments/apply', json={'project_id': p['id'], 'config': cfg})
    rid = resp.json()['id']

    status_resp = client.get(f'/deployments/{rid}')
    assert status_resp.status_code == 200
    deployment = status_resp.json()['deployment']
    assert deployment['status'] in {'queued', 'running', 'succeeded', 'failed'}
    assert deployment['config']['aws']['access_key'] == '[REDACTED]'

    logs_resp = client.get(f'/deployments/{rid}/logs')
    assert logs_resp.status_code == 200
    assert isinstance(logs_resp.json()['logs'], list)
