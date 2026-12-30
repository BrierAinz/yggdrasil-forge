"""Contrato público de la API v1.

R1 puede mover modelos, routers y servicios, pero no puede cambiar rutas,
operaciones ni esquemas por accidente. El hash se actualiza únicamente cuando
un cambio de API fue deliberado y tiene migración/documentación propia.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.main import app


# Schema 18 adds local append-only commercial-release authorization records. The
# endpoint cannot publish externally and fails closed unless exact current evidence
# satisfies every release gate.
EXPECTED_OPENAPI_SHA256 = "492e603bd2a465b9f43a5560d66550a0f17517148a78b1eebbd3861371d08713"
EXPECTED_PATHS = 105
EXPECTED_OPERATIONS = 123
EXPECTED_SCHEMAS = 78
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head", "trace"}


def _contract() -> tuple[str, dict[str, Any]]:
    spec = app.openapi()
    raw = json.dumps(
        spec,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest(), spec


def test_openapi_v1_no_cambia_sin_migracion_explicita() -> None:
    digest, spec = _contract()
    paths = spec["paths"]
    operations = sum(
        sum(method in HTTP_METHODS for method in path_item) for path_item in paths.values()
    )
    schemas = spec.get("components", {}).get("schemas", {})

    assert len(paths) == EXPECTED_PATHS
    assert operations == EXPECTED_OPERATIONS
    assert len(schemas) == EXPECTED_SCHEMAS
    assert digest == EXPECTED_OPENAPI_SHA256, (
        "El contrato OpenAPI cambió. Si fue intencional, documenta la migración "
        "y actualiza el hash; si no, conserva nombres, defaults y response_model."
    )
