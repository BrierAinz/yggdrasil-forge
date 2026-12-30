"""Tests del endpoint POST /agent/sequence (secuencias visuales para pipelines)."""

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.services.comfyui_client import ComfyUIUnavailable, ComfyUIValidationError

TOKEN = 'tok'
AUTH = {'Authorization': f'Bearer {TOKEN}'}
BODY = {'scene': 'empty cafeteria at night', 'duration_s': 10.0}

RESULT_OK = {
    'video': 'test_ab12cd34ef.mp4',
    'video_url': '/api/v1/videos/test_ab12cd34ef.mp4',
    'images': ['00.png', '01.png'],
    'image_urls': ['/api/v1/videos/frames/test/ab12cd34ef/00.png',
                   '/api/v1/videos/frames/test/ab12cd34ef/01.png'],
    'n_images': 2,
    'reused': 0,
}


@pytest.fixture
def agent_token(monkeypatch):
    from app.services import agent_auth

    monkeypatch.setattr(agent_auth, 'get_agent_token', lambda: TOKEN)
    return TOKEN


@pytest.fixture
def no_agent_token(monkeypatch):
    from app.services import agent_auth

    monkeypatch.setattr(agent_auth, 'get_agent_token', lambda: None)


def _mock_build_sequence(monkeypatch, return_value=None, side_effect=None):
    from app.routers import agent as agent_router

    mock = AsyncMock(return_value=return_value, side_effect=side_effect)
    monkeypatch.setattr(agent_router.sequences, 'build_sequence', mock)
    return mock


class TestSequenceAuth:
    def test_503_sin_token_configurado(self, client: TestClient, no_agent_token):
        response = client.post('/api/v1/agent/sequence', json=BODY)
        assert response.status_code == 503

    def test_401_sin_header(self, client: TestClient, agent_token):
        response = client.post('/api/v1/agent/sequence', json=BODY)
        assert response.status_code == 401

    def test_401_token_incorrecto(self, client: TestClient, agent_token):
        response = client.post(
            '/api/v1/agent/sequence', json=BODY,
            headers={'Authorization': 'Bearer no-es'},
        )
        assert response.status_code == 401

    def test_acepta_x_forja_token(self, client: TestClient, agent_token, monkeypatch):
        _mock_build_sequence(monkeypatch, return_value=dict(RESULT_OK))
        response = client.post(
            '/api/v1/agent/sequence', json=BODY, headers={'X-Forja-Token': TOKEN}
        )
        assert response.status_code == 200


class TestSequenceValidation:
    def test_422_sin_escena(self, client: TestClient, agent_token):
        response = client.post(
            '/api/v1/agent/sequence', json={'duration_s': 10.0}, headers=AUTH
        )
        assert response.status_code == 422

    def test_422_duracion_cero(self, client: TestClient, agent_token):
        response = client.post(
            '/api/v1/agent/sequence', json={**BODY, 'duration_s': 0}, headers=AUTH
        )
        assert response.status_code == 422

    def test_422_duracion_excesiva(self, client: TestClient, agent_token):
        response = client.post(
            '/api/v1/agent/sequence', json={**BODY, 'duration_s': 601}, headers=AUTH
        )
        assert response.status_code == 422

    def test_422_dim_excesivo(self, client: TestClient, agent_token):
        response = client.post(
            '/api/v1/agent/sequence', json={**BODY, 'dim': 0.9}, headers=AUTH
        )
        assert response.status_code == 422

    def test_422_cache_key_larga(self, client: TestClient, agent_token):
        response = client.post(
            '/api/v1/agent/sequence', json={**BODY, 'cache_key': 'x' * 65}, headers=AUTH
        )
        assert response.status_code == 422


class TestSequenceHappyPath:
    def test_devuelve_clip_montado(self, client: TestClient, agent_token, monkeypatch):
        _mock_build_sequence(monkeypatch, return_value=dict(RESULT_OK))
        response = client.post('/api/v1/agent/sequence', json=BODY, headers=AUTH)
        assert response.status_code == 200
        body = response.json()
        assert body['video'] == RESULT_OK['video']
        assert body['video_url'] == RESULT_OK['video_url']
        assert body['n_images'] == 2
        assert body['reused'] == 0
        assert body['elapsed_s'] >= 0

    def test_parametros_se_propagan(self, client: TestClient, agent_token, monkeypatch):
        mock = _mock_build_sequence(monkeypatch, return_value=dict(RESULT_OK))
        client.post(
            '/api/v1/agent/sequence',
            json={
                **BODY,
                'beats': ['plano uno'],
                'seconds_per_image': 4.0,
                'crossfade_s': 1.0,
                'dim': 0.3,
                'steps': 30,
                'seed': 7,
                'cache_key': 'capitulo-1',
                'force': True,
            },
            headers=AUTH,
        )
        kwargs = mock.await_args_list[0].kwargs
        assert kwargs['scene'] == BODY['scene']
        assert kwargs['beats'] == ['plano uno']
        assert kwargs['seconds_per_image'] == 4.0
        assert kwargs['crossfade_s'] == 1.0
        assert kwargs['dim'] == 0.3
        assert kwargs['steps'] == 30
        assert kwargs['seed'] == 7
        assert kwargs['cache_key'] == 'capitulo-1'
        assert kwargs['force'] is True


class TestSequenceErrores:
    def test_value_error_devuelve_422(self, client: TestClient, agent_token, monkeypatch):
        _mock_build_sequence(monkeypatch, side_effect=ValueError('scene no puede estar vacía'))
        response = client.post('/api/v1/agent/sequence', json=BODY, headers=AUTH)
        assert response.status_code == 422
        assert 'scene no puede estar vacía' in response.json()['detail']

    def test_validation_error_devuelve_422(self, client: TestClient, agent_token, monkeypatch):
        _mock_build_sequence(monkeypatch, side_effect=ComfyUIValidationError('workflow inválido'))
        response = client.post('/api/v1/agent/sequence', json=BODY, headers=AUTH)
        assert response.status_code == 422

    def test_comfyui_caido_devuelve_503(self, client: TestClient, agent_token, monkeypatch):
        _mock_build_sequence(monkeypatch, side_effect=ComfyUIUnavailable('caído'))
        response = client.post('/api/v1/agent/sequence', json=BODY, headers=AUTH)
        assert response.status_code == 503
        assert response.json()['detail'] == 'ComfyUI no disponible'

    def test_timeout_devuelve_504(self, client: TestClient, agent_token, monkeypatch):
        _mock_build_sequence(monkeypatch, side_effect=TimeoutError('timeout esperando el resultado'))
        response = client.post('/api/v1/agent/sequence', json=BODY, headers=AUTH)
        assert response.status_code == 504
        assert 'timeout' in response.json()['detail']

    def test_cliente_desconectado_devuelve_499(self, client: TestClient, agent_token, monkeypatch):
        """Un run abortado no debe dejar la GPU generando para nadie."""
        from app.services.sequences import SequenceAborted

        _mock_build_sequence(monkeypatch,
                             side_effect=SequenceAborted('cliente desconectado tras 3 de 8 imágenes'))
        response = client.post('/api/v1/agent/sequence', json=BODY, headers=AUTH)

        assert response.status_code == 499
        assert '3 de 8' in response.json()['detail']

    def test_el_handler_pasa_el_detector_de_desconexion(self, client: TestClient,
                                                        agent_token, monkeypatch):
        mock = _mock_build_sequence(monkeypatch, return_value=RESULT_OK)
        client.post('/api/v1/agent/sequence', json=BODY, headers=AUTH)

        assert callable(mock.await_args.kwargs['is_aborted']), \
            'sin este callable la secuencia no puede cortarse sola'


class TestSequenceCapabilities:
    def test_capabilities_lista_el_endpoint(self, client: TestClient, agent_token):
        response = client.get('/api/v1/agent/capabilities')
        assert response.status_code == 200
        endpoints = response.json()['endpoints']
        assert 'POST /api/v1/agent/sequence' in endpoints
