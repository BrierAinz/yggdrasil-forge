"""El 422 de validación debe sobrevivir a valores no finitos en el body.

``json.loads`` acepta los literales no estándar ``NaN``/``Infinity``, y es
exactamente lo que produce ``json.dumps`` de Python por defecto — o sea lo que
mandan los consumidores de este ecosistema (Shorts Forge, los tools de
the local API) si un cálculo se les va a infinito. Pydantic rechaza ese valor en un
campo entero, pero el detalle del 422 incluye el input recibido: al serializar
la respuesta con ``allow_nan=False`` explotaba y el cliente recibía un 500 sin
pistas en vez del 422 que dice qué campo está mal.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import _json_safe, app


def _post(body: str):
    client = TestClient(app, raise_server_exceptions=False)
    return client.post('/api/v1/generate', content=body,
                       headers={'Content-Type': 'application/json'})


@pytest.mark.parametrize('body,campo', [
    ('{"prompt":"x","width":Infinity}', 'width'),
    ('{"prompt":"x","height":Infinity}', 'height'),
    ('{"prompt":"x","steps":-Infinity}', 'steps'),
    ('{"prompt":"x","seed":Infinity}', 'seed'),
])
def test_entero_no_finito_da_422_no_500(body, campo):
    resp = _post(body)
    assert resp.status_code == 422, resp.text
    assert campo in resp.text


def test_el_detalle_identifica_el_campo_y_el_motivo():
    resp = _post('{"prompt":"x","width":Infinity}')
    detalle = resp.json()['detail']
    assert isinstance(detalle, list)
    assert detalle[0]['loc'][-1] == 'width'
    assert 'finite' in detalle[0]['msg'].lower()


def test_body_valido_sigue_pasando_la_validacion():
    """Anti-regresión: el handler no debe interferir con requests normales."""
    resp = _post('{"width":"no-soy-un-numero"}')
    assert resp.status_code == 422
    campos = {tuple(e['loc']) for e in resp.json()['detail']}
    assert ('body', 'prompt') in campos, 'debe seguir reportando el prompt faltante'
    assert ('body', 'width') in campos


class TestJsonSafe:
    def test_deja_intactos_los_valores_serializables(self):
        payload = {'a': 1, 'b': 'x', 'c': [1.5, True, None], 'd': {'e': 2}}
        assert _json_safe(payload) == payload

    @pytest.mark.parametrize('valor', [float('inf'), float('-inf'), float('nan')])
    def test_convierte_los_no_finitos_a_texto(self, valor):
        assert _json_safe(valor) == repr(valor)

    def test_recorre_estructuras_anidadas(self):
        salida = _json_safe({'lista': [{'v': float('inf')}]})
        assert salida == {'lista': [{'v': 'inf'}]}

    def test_objetos_desconocidos_se_vuelven_texto(self):
        class Raro:
            def __str__(self):
                return 'raro'

        assert _json_safe(Raro()) == 'raro'
