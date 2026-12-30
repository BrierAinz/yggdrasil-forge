import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

# Both modules are application code. Keep them in source distributions.
from app.main import app  # noqa: E402


class _NoGpuComfyUI:
    """Deterministic broker client; tests never contact a real ComfyUI/GPU."""

    _sequence = 0

    def __init__(self) -> None:
        self._history = {}

    async def get_queue(self):
        return {"queue_running": [], "queue_pending": []}

    async def submit_workflow(self, _workflow, front: bool = False):
        type(self)._sequence += 1
        prompt_id = f"pytest-comfy-{type(self)._sequence}"
        self._history[prompt_id] = {
            "outputs": {},
            "status": {"status_str": "success", "completed": True, "front": front},
        }
        return prompt_id

    async def get_history(self, prompt_id):
        entry = self._history.get(prompt_id)
        return {prompt_id: entry} if entry is not None else {}

    async def cancel_pending(self, _prompt_id):
        return None

    async def interrupt(self):
        return None


MINIMUM_FULL_SUITE_ITEMS = 1400


def pytest_collection_finish(session):
    """Impide un falso verde de CI si una dependencia colapsa la colección.

    La compuerta se activa solo para la corrida completa de CI, de modo que
    los desarrolladores todavía puedan ejecutar un archivo o test aislado.
    """
    if os.getenv("FORJA_ENFORCE_FULL_COLLECTION") != "1":
        return
    collected = len(session.items)
    if collected < MINIMUM_FULL_SUITE_ITEMS:
        raise pytest.UsageError(
            "La suite de Forja colectó "
            f"{collected} casos; se esperaban al menos {MINIMUM_FULL_SUITE_ITEMS}. "
            "Revisa versiones, imports y parametrizaciones antes de aceptar CI."
        )


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def tmp_data(monkeypatch, tmp_path):
    """Aísla los datos de tests para no tocar el disco real."""
    monkeypatch.setenv("FORJA_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("FORJA_DB_PATH", str(tmp_path / "forja.sqlite3"))
    monkeypatch.setenv("FORJA_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setenv("FORJA_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    from app.services import settings as settings_service
    monkeypatch.setattr(
        settings_service,
        "get_settings",
        lambda: {"comfyui_url": None, "output_dir": None, "vram_tier": "12gb"},
    )

    # El historial NO estaba aislado acá: `history._HISTORY_PATH` apunta a
    # data/history.json, el archivo REAL que la UI muestra en la pestaña
    # Historial. Cada test que posteaba a /generate le agregaba una entrada.
    # Cuatro archivos de test lo parcheaban por su cuenta, pero los que no
    # (test_multicontrol.py) escribían de verdad: se encontraron 97 entradas
    # basura de 230 — el 42% del historial del usuario era relleno de la
    # suite, todas con prompt_id "pid-multi-ok" y sin prompt ni fecha.
    #
    # Se detectó ejecutando la app: React avisaba de claves duplicadas en
    # HistoryPanel, no lo vio ninguno de los 1042 tests. Mismo patrón que la
    # fuga del estado de otras aplicaciones.
    from app.services import history as history_service
    monkeypatch.setattr(
        history_service, "_HISTORY_PATH", tmp_path / "history.json", raising=False
    )

    # Los runtimes se construyen al importar app.main, antes de que esta fixture
    # pueda fijar FORJA_DB_PATH. Reemplazar todos los puntos de acceso evita que
    # route fuzzing o un TestClient escriban en data/forja.sqlite3.
    from app.application.generation import broker_runtime
    from app.application.generation.broker_runtime import GenerationBrokerRuntime
    from app.application.pipelines.runtime import PipelineRuntime
    from app.persistence.database import Database
    from app.routers import agent as agent_router
    from app.routers import apparel as apparel_router
    from app.routers import pipelines as pipelines_router
    import app.main as main_module

    database = Database(tmp_path / "forja.sqlite3")
    generation_runtime = GenerationBrokerRuntime(
        database,
        client_factory=_NoGpuComfyUI,
        worker_id="pytest-generation-worker",
    )
    pipeline_runtime = PipelineRuntime(database)
    monkeypatch.setattr(broker_runtime, "runtime", generation_runtime)
    monkeypatch.setattr(agent_router, "runtime", pipeline_runtime)
    monkeypatch.setattr(apparel_router, "runtime", pipeline_runtime)
    monkeypatch.setattr(pipelines_router, "runtime", pipeline_runtime)
    monkeypatch.setattr(main_module, "pipeline_runtime", pipeline_runtime)
