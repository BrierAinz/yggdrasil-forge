"""Personajes en el Canvas: /img2img y /inpaint aceptan ``character``.

El personaje aporta IDENTIDAD —checkpoint, LoRAs, trigger, negativo— a una
operación img2img/inpaint. Los sliders del Canvas (steps/cfg/denoise) NO los
toca: son propiedades de la operación, no del personaje. Mismo criterio que en
las secuencias de video con width/height.

El motor se stubbea (``_StubEngine`` / ``_StubUploadClient`` de
test_generation_input) y la biblioteca de personajes se aísla a tmp_path: ni
red ni disco real.
"""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

from app.services import characters

# Reusar los stubs del test de input, que ya reemplazan ComfyUIClient + engine.
from tests.test_generation_input import _StubEngine, _StubUploadClient  # noqa: E402


@pytest.fixture
def isolated_characters_fs(monkeypatch, tmp_path):
    target_dir = tmp_path / "data"
    target_file = target_dir / "characters.json"
    target_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(characters, "DATA_DIR", target_dir)
    monkeypatch.setattr(characters, "CHARACTERS_FILE", target_file)
    return target_file


@pytest.fixture
def stubbed(monkeypatch):
    from app.routers import generation as generation_router

    upload = _StubUploadClient()
    engine = _StubEngine()
    monkeypatch.setattr(generation_router, "ComfyUIClient", lambda: upload)
    monkeypatch.setattr(generation_router, "engine", engine)
    return {"upload": upload, "engine": engine}


def _png() -> bytes:
    return b"\x89PNG\r\n\x1a\nfake"


def _img():
    return ("image", ("a.png", io.BytesIO(_png()), "image/png"))


def _mask():
    return ("mask", ("m.png", io.BytesIO(_png()), "image/png"))


@pytest.fixture
def moonfern(isolated_characters_fs):
    """Un personaje con checkpoint, LoRA, trigger y negativo."""
    characters.save_character(
        name="Moonfern",
        model="moonfern.safetensors",
        trigger="moonfern",
        loras=[{"name": "moonfern-lora", "strength": 0.8}],
        negative="blurry",
        defaults={"steps": 8},
    )


class TestImg2ImgCharacter:
    def test_aplica_checkpoint_loras_trigger_y_negativo(
        self, stubbed, moonfern, client: TestClient
    ):
        r = client.post(
            "/api/v1/generate/img2img",
            data={"prompt": "sentada en un café", "character": "moonfern"},
            files=[_img()],
        )
        assert r.status_code == 202, r.text
        call = stubbed["engine"].img2img_calls[-1]
        assert call["prompt"] == "moonfern, sentada en un café"
        assert call["model"] == "moonfern.safetensors"
        assert call["loras"] == [{"name": "moonfern-lora", "strength": 0.8}]
        assert call["negative_prompt"] == "blurry"

    def test_los_sliders_del_canvas_no_los_pisa_el_personaje(
        self, stubbed, moonfern, client: TestClient
    ):
        # El personaje tiene defaults steps=8, pero el Canvas manda steps=25:
        # gana el Canvas. Los steps son de la operación, no de la identidad.
        r = client.post(
            "/api/v1/generate/img2img",
            data={"prompt": "x", "character": "moonfern", "steps": "25", "denoise": "0.5"},
            files=[_img()],
        )
        assert r.status_code == 202, r.text
        call = stubbed["engine"].img2img_calls[-1]
        assert call["steps"] == 25
        assert call["denoise"] == 0.5

    def test_checkpoint_explicito_gana_al_del_personaje(
        self, stubbed, moonfern, client: TestClient
    ):
        r = client.post(
            "/api/v1/generate/img2img",
            data={"prompt": "x", "character": "moonfern", "model": "otro.safetensors"},
            files=[_img()],
        )
        assert r.status_code == 202, r.text
        assert stubbed["engine"].img2img_calls[-1]["model"] == "otro.safetensors"

    def test_sin_character_no_cambia_nada(self, stubbed, moonfern, client: TestClient):
        r = client.post(
            "/api/v1/generate/img2img",
            data={"prompt": "un gato"},
            files=[_img()],
        )
        assert r.status_code == 202, r.text
        call = stubbed["engine"].img2img_calls[-1]
        assert call["prompt"] == "un gato"
        assert call["model"] is None

    def test_character_inexistente_es_422_con_lista(
        self, stubbed, moonfern, client: TestClient
    ):
        r = client.post(
            "/api/v1/generate/img2img",
            data={"prompt": "x", "character": "fantasma"},
            files=[_img()],
        )
        assert r.status_code == 422
        assert "fantasma" in r.json()["detail"]
        # No debe haber tocado el motor.
        assert stubbed["engine"].img2img_calls == []


class TestInpaintCharacter:
    def test_aplica_la_identidad_del_personaje(
        self, stubbed, moonfern, client: TestClient
    ):
        r = client.post(
            "/api/v1/generate/inpaint",
            data={"prompt": "un sombrero", "character": "moonfern"},
            files=[_img(), _mask()],
        )
        assert r.status_code == 202, r.text
        call = stubbed["engine"].inpaint_calls[-1]
        assert call["prompt"] == "moonfern, un sombrero"
        assert call["model"] == "moonfern.safetensors"
        assert call["loras"] == [{"name": "moonfern-lora", "strength": 0.8}]

    def test_character_inexistente_es_422(self, stubbed, moonfern, client: TestClient):
        r = client.post(
            "/api/v1/generate/inpaint",
            data={"prompt": "x", "character": "fantasma"},
            files=[_img(), _mask()],
        )
        assert r.status_code == 422
        assert stubbed["engine"].inpaint_calls == []


class TestCharacterLlegaAlMotorParaRegistro:
    """El id del personaje viaja hasta el motor, que lo guarda en el historial.

    Sin esto, "qué generé con Moonfern" no se puede responder: la imagen solo
    tiene el prompt con el trigger fundido, no el id.
    """

    def test_img2img_pasa_character_al_motor(
        self, stubbed, moonfern, client: TestClient
    ):
        client.post(
            "/api/v1/generate/img2img",
            data={"prompt": "x", "character": "moonfern"},
            files=[_img()],
        )
        assert stubbed["engine"].img2img_calls[-1]["character"] == "moonfern"

    def test_inpaint_pasa_character_al_motor(
        self, stubbed, moonfern, client: TestClient
    ):
        client.post(
            "/api/v1/generate/inpaint",
            data={"prompt": "x", "character": "moonfern"},
            files=[_img(), _mask()],
        )
        assert stubbed["engine"].inpaint_calls[-1]["character"] == "moonfern"

    def test_sin_character_el_motor_recibe_none(
        self, stubbed, moonfern, client: TestClient
    ):
        client.post(
            "/api/v1/generate/img2img",
            data={"prompt": "x"},
            files=[_img()],
        )
        assert stubbed["engine"].img2img_calls[-1]["character"] is None
