"""Tests de la resolucion de personajes en el flujo de generacion.

Cubre ``app.services.characters.aplicar_personaje`` (la pieza nueva) y la
integracion con los routers ``/generate`` y ``/agent/generate``.

Aislamiento: ``monkeypatch`` sobre ``characters.DATA_DIR`` /
``characters.CHARACTERS_FILE`` para no tocar nunca el JSON real.

Convención: cada test verifica UNA regla. Si revertis el fix correspondiente,
ese test debe pasar de verde a rojo (no hace falta automatizar los reverses,
los tests apuntan al comportamiento).
"""

from __future__ import annotations

import pytest

from app.services import characters
from app.routers.generation import GenerationRequest
from app.routers.agent import AgentGenerateRequest


# ---------------------------------------------------------------------------
# Fixture comun: aísla DATA_DIR/CHARACTERS_FILE a tmp_path (mismo patron
# que test_characters.py).
# ---------------------------------------------------------------------------


@pytest.fixture
def isolated_characters_fs(monkeypatch, tmp_path):
    """Redirige ``DATA_DIR`` y ``CHARACTERS_FILE`` a un tmp_path."""
    target_dir = tmp_path / "data"
    target_file = target_dir / "characters.json"
    target_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(characters, "DATA_DIR", target_dir)
    monkeypatch.setattr(characters, "CHARACTERS_FILE", target_file)
    return target_file


@pytest.fixture
def nota(isolated_characters_fs):
    """Crea un personaje 'moonfern' con todos los campos."""
    return characters.save_character(
        name="Moonfern",
        description="Vampiro obsesivo",
        model="dpo-sdxl.safetensors",
        trigger="moonfern",
        loras=[{"name": "moonfern-detail", "strength": 0.8}],
        negative="blurry, lowres",
        defaults={"steps": 28, "cfg": 6.5, "sampler": "dpmpp_2m"},
    )


# ---------------------------------------------------------------------------
# Tests unitarios: cada regla de aplicar_personaje.
# ---------------------------------------------------------------------------


class TestAplicarPersonajeError:
    def test_character_inexistente_lanza_value_error(self, isolated_characters_fs):
        """Un id desconocido -> ValueError con la lista de ids disponibles."""
        with pytest.raises(ValueError) as exc:
            characters.aplicar_personaje(
                {"prompt": "x"},
                {"prompt"},
                "no-existe",
            )
        # Mensaje accionable: lista los ids disponibles (vacio en este caso).
        msg = str(exc.value)
        assert "no-existe" in msg
        assert "no existe" in msg

    def test_character_inexistente_lista_ids_cuando_hay_otros(
        self, isolated_characters_fs, nota
    ):
        """Cuando hay al menos un personaje, se lista en el error."""
        with pytest.raises(ValueError) as exc:
            characters.aplicar_personaje({"prompt": "x"}, {"prompt"}, "fantasma")
        assert "moonfern" in str(exc.value)


class TestAplicarPersonajeTrigger:
    def test_trigger_se_ante_pone_al_prompt(self, isolated_characters_fs, nota):
        """El trigger va PRIMERO, separado por coma y espacio."""
        resultado = characters.aplicar_personaje(
            {"prompt": "en la biblioteca"},
            {"prompt"},
            "moonfern",
        )
        assert resultado["prompt"] == "moonfern, en la biblioteca"

    def test_trigger_ya_presente_no_se_duplica(self, isolated_characters_fs, nota):
        """Si el prompt ya contiene el trigger (case-insensitive), no se duplica."""
        resultado = characters.aplicar_personaje(
            {"prompt": "MoonFern sentado en la biblioteca"},
            {"prompt"},
            "moonfern",
        )
        # No aparece "moonfern, moonfern":
        assert resultado["prompt"] == "MoonFern sentado en la biblioteca"
        # El trigger sigue, una sola vez.
        assert resultado["prompt"].lower().count("moonfern") == 1

    def test_trigger_vacio_no_toca_prompt(self, isolated_characters_fs):
        """Personaje sin trigger: el prompt pasa igual."""
        characters.save_character(
            name="SinTrigger",
            trigger="",
            model="cualquiera.safetensors",
        )
        resultado = characters.aplicar_personaje(
            {"prompt": "paisaje"},
            {"prompt"},
            "sintrigger",
        )
        assert resultado["prompt"] == "paisaje"


class TestAplicarPersonajeNegative:
    def test_negative_rellena_prompt_vacio(self, isolated_characters_fs, nota):
        """Si negative_prompt viene vacio, queda el del personaje."""
        resultado = characters.aplicar_personaje(
            {"prompt": "x", "negative_prompt": ""},
            {"prompt", "negative_prompt"},
            "moonfern",
        )
        assert resultado["negative_prompt"] == "blurry, lowres"

    def test_negative_concatena_con_separador(self, isolated_characters_fs, nota):
        """Si negative_prompt viene con algo, se concatena con ', '."""
        resultado = characters.aplicar_personaje(
            {"prompt": "x", "negative_prompt": "watermark"},
            {"prompt", "negative_prompt"},
            "moonfern",
        )
        assert resultado["negative_prompt"] == "watermark, blurry, lowres"

    def test_negative_ya_presente_no_se_duplica(self, isolated_characters_fs, nota):
        """Si el negative_prompt ya incluye el del personaje, no se duplica."""
        resultado = characters.aplicar_personaje(
            {"prompt": "x", "negative_prompt": "blurry, lowres, watermark"},
            {"prompt", "negative_prompt"},
            "moonfern",
        )
        # No aparece dos veces "blurry, lowres":
        assert resultado["negative_prompt"].lower().count("blurry, lowres") == 1

    def test_negative_prompt_provisto_y_cliente_mando_otra_cosa_vence_cliente(
        self, isolated_characters_fs, nota
    ):
        """Cuando el cliente provio negative_prompt, NO se pisa con el del
        personaje: solo se concatena lo que no este. (Lo explicito del cliente
        gana.)"""
        resultado = characters.aplicar_personaje(
            {"prompt": "x", "negative_prompt": "totally-different"},
            {"prompt", "negative_prompt"},
            "moonfern",
        )
        # El del cliente se preserva y se concatena el del personaje.
        assert resultado["negative_prompt"].startswith("totally-different")
        assert "blurry, lowres" in resultado["negative_prompt"]


class TestAplicarPersonajeModel:
    def test_cliente_no_provee_model_gana_personaje(self, isolated_characters_fs, nota):
        """Sin 'model' en provistos, se usa el del personaje."""
        resultado = characters.aplicar_personaje(
            {"prompt": "x"},
            {"prompt"},
            "moonfern",
        )
        assert resultado["model"] == "dpo-sdxl.safetensors"

    def test_cliente_provee_model_gana_cliente(self, isolated_characters_fs, nota):
        """Con 'model' en provistos, gana el del cliente."""
        resultado = characters.aplicar_personaje(
            {"prompt": "x", "model": "mi-checkpoint.safetensors"},
            {"prompt", "model"},
            "moonfern",
        )
        assert resultado["model"] == "mi-checkpoint.safetensors"

    def test_cliente_provee_model_none_gana_personaje(self, isolated_characters_fs, nota):
        """Si el cliente mando 'model' pero con None, se aplica el del personaje."""
        resultado = characters.aplicar_personaje(
            {"prompt": "x", "model": None},
            {"prompt", "model"},
            "moonfern",
        )
        assert resultado["model"] == "dpo-sdxl.safetensors"


class TestAplicarPersonajeLoras:
    def test_cliente_no_provee_loras_gana_personaje(self, isolated_characters_fs, nota):
        """Sin 'loras' en provistos, se usan los del personaje."""
        resultado = characters.aplicar_personaje(
            {"prompt": "x"},
            {"prompt"},
            "moonfern",
        )
        assert len(resultado["loras"]) == 1
        assert resultado["loras"][0]["name"] == "moonfern-detail"

    def test_cliente_provee_loras_no_vacia_gana_cliente(self, isolated_characters_fs, nota):
        """Con 'loras' en provistos y lista no vacia, gana el del cliente."""
        resultado = characters.aplicar_personaje(
            {"prompt": "x", "loras": [{"name": "otro-lora", "strength": 0.5}]},
            {"prompt", "loras"},
            "moonfern",
        )
        assert len(resultado["loras"]) == 1
        assert resultado["loras"][0]["name"] == "otro-lora"

    def test_cliente_provee_loras_vacia_gana_personaje(self, isolated_characters_fs, nota):
        """Si la lista de loras del cliente esta vacia, se aplica la del personaje."""
        resultado = characters.aplicar_personaje(
            {"prompt": "x", "loras": []},
            {"prompt", "loras"},
            "moonfern",
        )
        assert len(resultado["loras"]) == 1
        assert resultado["loras"][0]["name"] == "moonfern-detail"


class TestAplicarPersonajeDefaults:
    def test_default_no_provisto_se_aplica(self, isolated_characters_fs, nota):
        """Campos de defaults NO provistos se rellenan.

        El dict de entrada imita a ``request.model_dump()``, que es como lo
        llama el router de verdad: trae TODOS los campos, ya con el default
        del modelo pydantic (steps=30, cfg=7.0). Un dict minimo tipo
        ``{"prompt": "x"}`` NO sirve acá: con él pasa igual una
        implementación que solo rellene cuando el valor actual es None, y esa
        implementación deja de aplicar los defaults del personaje en la
        generación real. Pasó: se generó una imagen con 30 pasos teniendo el
        personaje steps=28, y ningún test lo vio.
        """
        resultado = characters.aplicar_personaje(
            {
                "prompt": "x",
                "steps": 30,
                "cfg": 7.0,
                "width": 1024,
                "height": 1024,
                "sampler": None,
            },
            {"prompt"},
            "moonfern",
        )
        assert resultado["steps"] == 28
        assert resultado["cfg"] == 6.5
        assert resultado["sampler"] == "dpmpp_2m"

    def test_default_provisto_no_se_pisa(self, isolated_characters_fs, nota):
        """Campo provisto por el cliente NO se pisa con el del personaje."""
        resultado = characters.aplicar_personaje(
            {"prompt": "x", "steps": 50},
            {"prompt", "steps"},
            "moonfern",
        )
        assert resultado["steps"] == 50  # cliente
        # El resto sigue siendo del personaje:
        assert resultado["cfg"] == 6.5
        assert resultado["sampler"] == "dpmpp_2m"

    def test_default_provisto_con_valor_default_no_se_pisa(self, isolated_characters_fs, nota):
        """PASO CRITICO: si el cliente manda steps=30 (que coincide con el
        default del modelo pydantic), DEBE ganar su eleccion, no el del
        personaje. Esto es lo que model_fields_set distingue."""
        resultado = characters.aplicar_personaje(
            {"prompt": "x", "steps": 30},
            {"prompt", "steps"},
            "moonfern",
        )
        assert resultado["steps"] == 30  # NO 28

    def test_default_sampler_no_provisto_vacio_pisa_personaje(self, isolated_characters_fs):
        """Si el campo del personaje es un string y el actual es '', se aplica."""
        characters.save_character(
            name="ConSampler",
            model="cualquiera.safetensors",
            defaults={"sampler": "euler"},
        )
        # 'sampler' default del modelo pydantic es None -> cae al if None.
        resultado = characters.aplicar_personaje(
            {"prompt": "x"},
            {"prompt"},
            "consampler",
        )
        assert resultado["sampler"] == "euler"


class TestAplicarPersonajeInmutabilidad:
    def test_no_muta_el_dict_de_entrada(self, isolated_characters_fs, nota):
        """La funcion devuelve uno nuevo; el original no cambia."""
        original = {"prompt": "x"}
        copia = dict(original)
        resultado = characters.aplicar_personaje(original, {"prompt"}, "moonfern")
        # El original sigue igual:
        assert original == copia
        # El resultado tiene el trigger antepuesto:
        assert resultado["prompt"] == "moonfern, x"


# ---------------------------------------------------------------------------
# Tests via TestClient: 422 en POST /generate con character inexistente.
# ---------------------------------------------------------------------------


class TestGenerationRouterCharacter:
    def test_post_generate_character_inexistente_devuelve_422(self, client):
        """POST /generate con character que no existe -> 422 con lista de ids."""
        # No necesitamos aislar personajes: la biblioteca ya esta vacia
        # (o tiene lo que tenga) y la respuesta lista los disponibles.
        resp = client.post(
            "/api/v1/generate",
            json={"prompt": "x", "character": "fantasma-xyz"},
        )
        assert resp.status_code == 422
        body = resp.json()
        # FastAPI envuelve el detail en 'detail'.
        detail = body.get("detail", "")
        assert "fantasma-xyz" in detail
        assert "no existe" in detail

    def test_post_generate_sin_character_no_resuelve(self, client):
        """Sin 'character', el flujo sigue exactamente como antes."""
        resp = client.post(
            "/api/v1/generate",
            json={"prompt": "x"},
        )
        # No debe ser 422 por el personaje: o es 202 (aceptado) o 503
        # (ComfyUI no disponible en CI), nunca 422 por character.
        assert resp.status_code != 422 or "no existe" not in str(resp.json())


# ---------------------------------------------------------------------------
# Tests de resolucion real: con TestClient, monkeypatch sobre la biblioteca
# para sembrar un personaje y verificar que el handler lo USÓ.
# ---------------------------------------------------------------------------


class TestGenerationRouterResolucionReal:
    """Interceptamos ``engine.generate`` para capturar qué recibe: el handler
    debe haber aplicado el personaje antes de invocar el motor."""

    def test_character_resuelve_en_engine_generate(
        self, client, isolated_characters_fs, monkeypatch
    ):
        characters.save_character(
            name="Moonfern",
            model="dpo-sdxl.safetensors",
            trigger="moonfern",
            loras=[{"name": "moonfern-detail", "strength": 0.8}],
        )
        capturado = {}

        async def fake_generate(**kwargs):
            capturado.update(kwargs)
            return "prompt-id-fake"

        # El router importa el engine en el modulo; parcheamos la instancia.
        from app.routers import generation as generation_router
        monkeypatch.setattr(generation_router.engine, "generate", fake_generate)

        resp = client.post(
            "/api/v1/generate",
            json={"prompt": "sentada en la biblioteca", "character": "moonfern"},
        )
        # 202 = aceptado (fake generate no lanza).
        assert resp.status_code == 202, resp.text
        assert capturado["prompt"] == "moonfern, sentada en la biblioteca"
        assert capturado["model"] == "dpo-sdxl.safetensors"
        assert capturado["loras"] == [{"name": "moonfern-detail", "strength": 0.8}]

    def test_character_no_sobreescribe_model_del_cliente(
        self, client, isolated_characters_fs, monkeypatch
    ):
        """Lo explicito del cliente gana: si mando model, el del personaje
        no se aplica."""
        characters.save_character(
            name="Moonfern",
            model="dpo-sdxl.safetensors",
            trigger="moonfern",
        )
        capturado = {}

        async def fake_generate(**kwargs):
            capturado.update(kwargs)
            return "prompt-id-fake"

        from app.routers import generation as generation_router
        monkeypatch.setattr(generation_router.engine, "generate", fake_generate)

        resp = client.post(
            "/api/v1/generate",
            json={
                "prompt": "sentada",
                "model": "mi-checkpoint.safetensors",
                "character": "moonfern",
            },
        )
        assert resp.status_code == 202, resp.text
        assert capturado["model"] == "mi-checkpoint.safetensors"
        # El trigger SI se aplica (no estaba en el prompt).
        assert capturado["prompt"] == "moonfern, sentada"


# ---------------------------------------------------------------------------
# Tests via TestClient: integracion con /agent/generate.
# ---------------------------------------------------------------------------


class TestAgentRouterCharacter:
    def test_agent_generate_character_inexistente_devuelve_422(
        self, client, monkeypatch
    ):
        """POST /agent/generate con character desconocido -> 422.

        La API de agente exige token (FORJA_AGENT_TOKEN). Lo seteamos en el
        entorno para que el handler llegue a la resolucion del personaje.
        """
        monkeypatch.setenv("FORJA_AGENT_TOKEN", "test-token-123")
        resp = client.post(
            "/api/v1/agent/generate",
            json={"prompt": "x", "character": "fantasma-xyz"},
            headers={"Authorization": "Bearer test-token-123"},
        )
        assert resp.status_code == 422, resp.text
        assert "fantasma-xyz" in resp.json().get("detail", "")


# ---------------------------------------------------------------------------
# Tests del contrato de pydantic: model_fields_set funciona como esperamos.
# ---------------------------------------------------------------------------


class TestRequestModelFieldsSet:
    """El corazon de la mision: ``model_fields_set`` distingue 'valor por
    default del modelo' de 'el cliente no me dijo nada'. Si esto no funciona,
    el feature entero falla."""

    def test_field_no_enviado_no_aparece_en_model_fields_set(self):
        """Pydantic solo pone en model_fields_set lo que el cliente mando."""
        req = GenerationRequest(prompt="x")
        assert "width" not in req.model_fields_set
        assert "steps" not in req.model_fields_set
        assert "model" not in req.model_fields_set
        assert "prompt" in req.model_fields_set

    def test_field_explicitado_aparece_en_model_fields_set(self):
        """Aunque el valor coincida con el default, si el cliente lo mando,
        aparece en model_fields_set."""
        req = GenerationRequest(prompt="x", steps=30)
        assert "steps" in req.model_fields_set

    def test_agent_request_field_no_enviado_no_aparece_en_model_fields_set(self):
        req = AgentGenerateRequest(prompt="x")
        assert "width" not in req.model_fields_set
        assert "model" not in req.model_fields_set
