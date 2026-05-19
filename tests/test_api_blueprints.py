from fastapi.testclient import TestClient

from dpe_api.app import create_app


def test_validate_blueprint_valid(auth_headers) -> None:
    client = TestClient(create_app())
    payload = {
        'config': {
            'cloud_provider': 'aws',
            'data_platforms': {'kafka': True},
            'configuration_management': 'scripts',
            'aws': {'rdbms_password': {'value_from_env': 'DPE_RDBMS_PASSWORD'}},
        }
    }
    response = client.post('/blueprints/validate', json=payload, headers=auth_headers)
    assert response.status_code == 200
    assert response.json() == {'valid': True, 'errors': []}


def test_validate_blueprint_invalid_provider(auth_headers) -> None:
    client = TestClient(create_app())
    payload = {
        'config': {
            'cloud_provider': 'foo',
            'data_platforms': {},
            'configuration_management': 'scripts',
        }
    }
    response = client.post('/blueprints/validate', json=payload, headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body['valid'] is False
    assert any(error['field'] == 'cloud_provider' for error in body['errors'])
