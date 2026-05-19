from fastapi.testclient import TestClient

from dpe_api.app import create_app


def test_create_and_get_project() -> None:
    client = TestClient(create_app())
    create = client.post('/projects', json={'name': 'demo', 'description': 'desc'})
    assert create.status_code == 200
    project = create.json()
    get = client.get(f"/projects/{project['id']}")
    assert get.status_code == 200
    assert get.json()['name'] == 'demo'


def test_get_missing_project() -> None:
    client = TestClient(create_app())
    response = client.get('/projects/missing')
    assert response.status_code == 404
