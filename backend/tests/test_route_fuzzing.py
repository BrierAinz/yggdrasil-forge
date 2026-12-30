"""Ningún endpoint debe responder 5xx ante un parámetro de path hostil.

Un input inválido merece 4xx (400/404/422); un 500 significa que una excepción
se escapó del handler y el cliente recibe un traceback en vez de una pista.
Esta sonda recorre TODAS las rutas con parámetros y las prueba con entradas
hostiles, así el chequeo cubre solo los endpoints que existan hoy.

Encontró cuatro bugs reales al escribirse (NUL byte en resolve_video, dest de
export-static, entero no finito en el body, prompt_id no-URL-safe). El 503 se
acepta a propósito: es la respuesta correcta cuando ComfyUI no está levantado,
que es el caso normal al correr los tests.
"""

from __future__ import annotations

import sys

import pytest
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from app.main import app

# Entradas que históricamente rompen resolución de paths, serialización o
# construcción de URLs.
HOSTILES = [
    '..',
    '../../STATUS.md',
    '..%2F..%2FSTATUS.md',
    '%00',
    '%2e%2e%2f',
    'con espacio',
    'a' * 300,
    'ñandú-ünïcode',
    '.',
    '$(whoami)',
    '<script>alert(1)</script>',
    'null%00byte',
]


def _rutas_con_parametros() -> list[tuple[str, str]]:
    salida: list[tuple[str, str]] = []
    for route in iter_route_contexts(app.routes):
        path = route.path or ''
        if '{' not in path:
            continue
        for metodo in (route.methods or set()):
            # Solo métodos sin cuerpo: POST/PUT necesitan payloads válidos que
            # no se pueden inventar de forma genérica.
            if metodo in ('GET', 'DELETE'):
                salida.append((metodo, path))
    return sorted(set(salida))


def _concretar(path: str, valor: str) -> str:
    while '{' in path:
        ini, fin = path.index('{'), path.index('}')
        path = path[:ini] + valor + path[fin + 1:]
    return path


RUTAS = _rutas_con_parametros()


def test_hay_rutas_para_sondear():
    """Si esto falla, el descubrimiento se rompió y el resto pasa en vacío.

    El mensaje trae diagnóstico porque el modo de fallo engaña: los tests de
    fuzzeo están parametrizados sobre ``RUTAS``, así que con la lista vacía
    **desaparecen de la colección** en vez de fallar. Se ve como "faltan ~157
    tests", no como "el descubrimiento se rompió". Pasó en la primera corrida
    en Linux: 0 rutas allá, 145 casos en Windows.
    """
    diagnostico = {
        'rutas_con_parametros': len(RUTAS),
        'rutas_totales_en_app': len(app.routes),
        'archivo_de_app_main': getattr(sys.modules.get('app.main'), '__file__', '?'),
        'muestra_de_paths': [getattr(r, 'path', '?') for r in iter_route_contexts(app.routes)][:15],
    }
    assert len(RUTAS) >= 10, diagnostico


@pytest.mark.parametrize('metodo,path', RUTAS)
@pytest.mark.parametrize('hostil', HOSTILES)
def test_parametro_hostil_no_produce_5xx(metodo, path, hostil):
    client = TestClient(app, raise_server_exceptions=False)

    respuesta = client.request(metodo, _concretar(path, hostil))

    # 503 = ComfyUI no disponible, legítimo con el stack apagado.
    assert respuesta.status_code < 500 or respuesta.status_code == 503, (
        f'{metodo} {path} con {hostil!r} respondió {respuesta.status_code}: '
        f'{respuesta.text[:200]}'
    )


def _rutas_con_query() -> list[tuple[str, str, str]]:
    """Rutas GET y cada uno de sus parámetros de *query*.

    La sonda de arriba solo cubre parámetros de *path*; los de query
    (``/images?character=``, ``?search=``, ``limit``/``offset``…) quedaban sin
    red. Un query param que llega al handler y toca el filesystem o la
    serialización puede reventar igual que uno de path — el bug del entero no
    finito en el body (STATUS 2026-07-25) fue de esa familia. Se descubren por
    introspección para cubrir solo lo que exista hoy, igual que ``RUTAS``.
    """
    salida: list[tuple[str, str, str]] = []
    for route in iter_route_contexts(app.routes):
        path = route.path or ''
        dependant = getattr(route, 'dependant', None)
        if dependant is None:
            continue
        if 'GET' not in (route.methods or set()):
            continue
        for field in dependant.query_params:
            salida.append(('GET', path, field.name))
    return sorted(set(salida))


RUTAS_QUERY = _rutas_con_query()


def test_hay_query_params_para_sondear():
    """Gemelo de ``test_hay_rutas_para_sondear`` para el descubrimiento de query.

    Si la introspección se rompe (otra versión de FastAPI, otro atributo), la
    parametrización queda vacía y los casos DESAPARECEN sin fallar. Este ancla
    evita el falso verde.
    """
    assert len(RUTAS_QUERY) >= 5, {
        'query_params_descubiertos': len(RUTAS_QUERY),
        'muestra': RUTAS_QUERY[:10],
    }


@pytest.mark.parametrize('metodo,path,query', RUTAS_QUERY)
@pytest.mark.parametrize('hostil', HOSTILES)
def test_query_param_hostil_no_produce_5xx(metodo, path, query, hostil):
    client = TestClient(app, raise_server_exceptions=False)

    # El path se concreta con un valor benigno: acá el foco es el query, el
    # path ya lo cubre la otra sonda. Un path inexistente da 404 (<500), ok.
    url = _concretar(path, 'x')
    respuesta = client.request(metodo, url, params={query: hostil})

    # Se toleran los *gateway errors* además de 4xx: un query param puede
    # llegar a una dependencia externa (ComfyUI → 503, HuggingFace en
    # /manager/search → 502/504 cuando HF timeoutea). Eso es un fallo honesto
    # de upstream con detalle accionable, no la excepción escapada que esta
    # sonda persigue. Un 500 sí sería el bug (traceback en vez de pista).
    assert respuesta.status_code < 500 or respuesta.status_code in (502, 503, 504), (
        f'{metodo} {path} ?{query}={hostil!r} respondió {respuesta.status_code}: '
        f'{respuesta.text[:200]}'
    )
