"""Tests de personajes en secuencias visuales."""

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.services import characters, scene_prompts, sequences

TOKEN = "test-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
RESULT_OK = {
    "video": "test.mp4",
    "video_url": "/api/v1/videos/test.mp4",
    "images": ["00.png"],
    "image_urls": ["/api/v1/videos/frames/test/hash/00.png"],
    "n_images": 1,
    "reused": 0,
}


@pytest.fixture
def isolated_characters_fs(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(characters, "DATA_DIR", data_dir)
    monkeypatch.setattr(characters, "CHARACTERS_FILE", data_dir / "characters.json")


@pytest.fixture
def agent_token(monkeypatch):
    monkeypatch.setenv("FORJA_AGENT_TOKEN", TOKEN)


@pytest.fixture
def sequence_environment(monkeypatch, tmp_path):
    source = tmp_path / "generated.png"
    source.write_bytes(b"png")
    monkeypatch.setattr(sequences, "SEQUENCES_DIR", tmp_path / "sequences")
    monkeypatch.setattr(sequences, "VIDEOS_DIR", tmp_path / "videos")
    monkeypatch.setattr(sequences.gallery, "resolve_image", lambda _name: source)
    monkeypatch.setattr(sequences.video_engine, "build_kenburns_video", lambda *args, **kwargs: None)


@pytest.mark.asyncio
async def test_build_sequence_pasa_loras_y_negative_extra(sequence_environment):
    engine = AsyncMock()
    engine.generate_sync.return_value = {"images": ["generated.png"]}
    loras = [{"name": "personaje.safetensors", "strength": 0.8}]

    await sequences.build_sequence(
        engine,
        scene="same scene",
        beats=[],
        duration_s=1,
        loras=loras,
        negative_extra="bad anatomy",
        force=True,
    )

    kwargs = engine.generate_sync.await_args.kwargs
    assert kwargs["loras"] is loras
    assert kwargs["negative_prompt"] == f"{scene_prompts.NEGATIVE_PROMPT}, bad anatomy"


@pytest.mark.asyncio
async def test_build_sequence_sin_negative_extra_conserva_negativo_base(sequence_environment):
    engine = AsyncMock()
    engine.generate_sync.return_value = {"images": ["generated.png"]}

    await sequences.build_sequence(
        engine,
        scene="same scene",
        beats=[],
        duration_s=1,
        force=True,
    )

    assert engine.generate_sync.await_args.kwargs["negative_prompt"] == scene_prompts.NEGATIVE_PROMPT


def test_huella_cambia_con_loras_y_negative_extra():
    base = sequences._scene_fingerprint("same scene", [], loras=[], negative_extra="")
    otra_lora = sequences._scene_fingerprint(
        "same scene", [], loras=[{"name": "otra", "strength": 1.0}], negative_extra=""
    )
    otro_negativo = sequences._scene_fingerprint(
        "same scene", [], loras=[], negative_extra="bad anatomy"
    )

    assert base != otra_lora
    assert base != otro_negativo


def test_router_aplica_trigger_y_loras(
    client: TestClient, agent_token, isolated_characters_fs, monkeypatch
):
    characters.save_character(
        name="Moonfern",
        model="modelo.safetensors",
        trigger="moonfern",
        loras=[{"name": "moonfern-detail", "strength": 0.8}],
        negative="blurry",
    )
    from app.routers import agent as agent_router

    mock = AsyncMock(return_value=dict(RESULT_OK))
    monkeypatch.setattr(agent_router.sequences, "build_sequence", mock)

    response = client.post(
        "/api/v1/agent/sequence",
        json={"scene": "in a library", "duration_s": 1, "character": "moonfern"},
        headers=AUTH,
    )

    assert response.status_code == 200, response.text
    kwargs = mock.await_args.kwargs
    assert kwargs["scene"] == "moonfern, in a library"
    assert kwargs["model"] == "modelo.safetensors"
    assert kwargs["loras"] == [{"name": "moonfern-detail", "strength": 0.8}]
    assert kwargs["negative_extra"] == "blurry"


def test_huella_cambia_con_model_y_steps():
    """Todo lo que cambia las IMÁGENES tiene que entrar en la huella.

    Si no, la caché sirve las viejas y parece que el cambio no hizo nada —
    justo lo que motivó el flag ``force``. Con model y steps adentro la
    caché se invalida sola al cambiarlos, y ``force`` queda para regenerar
    a propósito con los mismos parámetros.
    """
    base = sequences._scene_fingerprint("same scene", [], model="a.safetensors", steps=22)

    assert base != sequences._scene_fingerprint(
        "same scene", [], model="b.safetensors", steps=22
    )
    assert base != sequences._scene_fingerprint(
        "same scene", [], model="a.safetensors", steps=30
    )


def test_router_aplica_steps_del_personaje(
    client: TestClient, agent_token, isolated_characters_fs, monkeypatch
):
    """El `steps` del personaje se usa si el cliente no mandó uno propio."""
    characters.save_character(
        name="Lento", model="m.safetensors", defaults={"steps": 40}
    )
    from app.routers import agent as agent_router

    mock = AsyncMock(return_value=dict(RESULT_OK))
    monkeypatch.setattr(agent_router.sequences, "build_sequence", mock)

    response = client.post(
        "/api/v1/agent/sequence",
        json={"scene": "x", "duration_s": 1, "character": "lento"},
        headers=AUTH,
    )

    assert response.status_code == 200, response.text
    assert mock.await_args.kwargs["steps"] == 40


def test_router_steps_explicito_gana_al_del_personaje(
    client: TestClient, agent_token, isolated_characters_fs, monkeypatch
):
    characters.save_character(
        name="Lento", model="m.safetensors", defaults={"steps": 40}
    )
    from app.routers import agent as agent_router

    mock = AsyncMock(return_value=dict(RESULT_OK))
    monkeypatch.setattr(agent_router.sequences, "build_sequence", mock)

    response = client.post(
        "/api/v1/agent/sequence",
        json={"scene": "x", "duration_s": 1, "character": "lento", "steps": 12},
        headers=AUTH,
    )

    assert response.status_code == 200, response.text
    assert mock.await_args.kwargs["steps"] == 12


def test_capabilities_anuncia_character_sin_filtrar_la_lista(
    client: TestClient, agent_token, isolated_characters_fs
):
    """El documento de capacidades es PÚBLICO (sin auth).

    Tiene que anunciar que existe el campo `character` y dónde consultar la
    lista, pero no volcar los nombres: son del operador.
    """
    characters.save_character(name="Secreta", model="m.safetensors")

    response = client.get("/api/v1/agent/capabilities")

    assert response.status_code == 200
    body = response.json()
    assert "GET /api/v1/characters" in body["endpoints"]
    assert "character" in body["features"]
    assert "Secreta" not in response.text
    assert "secreta" not in response.text


def test_router_personaje_inexistente_devuelve_422(
    client: TestClient, agent_token, isolated_characters_fs
):
    response = client.post(
        "/api/v1/agent/sequence",
        json={"scene": "x", "duration_s": 1, "character": "fantasma"},
        headers=AUTH,
    )

    assert response.status_code == 422
    assert "fantasma" in response.json()["detail"]
