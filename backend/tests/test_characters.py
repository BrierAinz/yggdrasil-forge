"""Tests del modulo app/services/characters.py y del router /characters.

Aislamos ``DATA_DIR``/``CHARACTERS_FILE`` con ``monkeypatch`` para no tocar
nunca ``data/characters.json``.

Hay dos bloques diferenciados:

* ``Test*``: tests unitarios del servicio, sin HTTP. Cubren generacion de
  ids, validacion de loras/defaults, persistencia, crud basico y mensajes
  de error exactos.
* ``Test*Router``: tests de integracion con ``TestClient`` que verifican
  los codigos 201/400/404 pedidos por la especificacion.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.services import characters


# ---------------------------------------------------------------------------
# Fixture comun: aísla DATA_DIR/CHARACTERS_FILE a tmp_path.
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


# ---------------------------------------------------------------------------
# _generate_id: contrato identico a styles._generate_id.
# ---------------------------------------------------------------------------


class TestGenerateId:
    def test_basico_kebab_case(self):
        assert characters._generate_id("Moonfern") == "moonfern"

    def test_strip_espacios_extremos(self):
        assert characters._generate_id("  Moonfern  ") == "moonfern"

    def test_colapsa_espacios_multiples(self):
        assert characters._generate_id("Mi    Personaje") == "mi-personaje"

    def test_colapsa_guiones_multiples(self):
        assert characters._generate_id("a---b") == "a-b"

    def test_caracteres_especiales_se_filtran(self):
        assert characters._generate_id("???Moonfern!!!") == "moonfern"

    def test_nombre_largo_truncado_a_32(self):
        assert len(characters._generate_id("a" * 40)) == 32

    def test_nombre_vacio_retorna_string_vacio(self):
        assert characters._generate_id("") == ""

    def test_solo_caracteres_invalidos_retorna_string_vacio(self):
        assert characters._generate_id("???@@@###") == ""


# ---------------------------------------------------------------------------
# _load_characters / _save_characters: comportamiento del filesystem.
# ---------------------------------------------------------------------------


class TestLoadCharacters:
    def test_archivo_inexistente_retorna_lista_vacia(self, isolated_characters_fs):
        assert not isolated_characters_fs.exists()
        assert characters._load_characters() == []

    def test_archivo_json_invalido_retorna_lista_vacia(self, isolated_characters_fs):
        # Sin builtin: el archivo corrupto no se restaura, queda como [].
        isolated_characters_fs.write_text("{ no es json", encoding="utf-8")
        assert characters._load_characters() == []

    def test_json_no_lista_retorna_lista_vacia(self, isolated_characters_fs):
        isolated_characters_fs.write_text('{"x": 1}', encoding="utf-8")
        assert characters._load_characters() == []

    def test_json_lista_vacia_se_retorna_tal_cual(self, isolated_characters_fs):
        isolated_characters_fs.write_text("[]", encoding="utf-8")
        assert characters._load_characters() == []


class TestSaveCharacters:
    def test_persiste_con_indent_dos_y_ensure_ascii_false(
        self, isolated_characters_fs
    ):
        import json

        characters._save_characters(
            [
                {
                    "id": "x",
                    "name": "X",
                    "description": "ñoño",
                    "model": None,
                    "trigger": "",
                    "loras": [],
                    "negative": "",
                    "defaults": {},
                }
            ]
        )
        contenido = isolated_characters_fs.read_text(encoding="utf-8")
        assert '"ñoño"' in contenido
        assert '  "id"' in contenido
        assert json.loads(contenido)[0]["id"] == "x"


# ---------------------------------------------------------------------------
# save_character
# ---------------------------------------------------------------------------


class TestSaveCharacter:
    def test_crea_persiste_y_retorna(self, isolated_characters_fs):
        nuevo = characters.save_character("Moonfern")
        assert nuevo["id"] == "moonfern"
        assert nuevo["name"] == "Moonfern"
        assert nuevo["model"] is None
        assert nuevo["trigger"] == ""
        assert nuevo["loras"] == []
        assert nuevo["negative"] == ""
        assert nuevo["defaults"] == {}
        # Persistio.
        en_disco = characters._load_characters()
        assert any(c["id"] == "moonfern" for c in en_disco)

    def test_persiste_campos_completos(self, isolated_characters_fs):
        nuevo = characters.save_character(
            "Mist",
            description="Gatita magica",
            model="SOL-ILv1",
            trigger="mist, white cat",
            loras=[{"name": "mist-style", "strength": 0.8}],
            negative="blurry",
            defaults={"steps": 25, "cfg": 7.0, "clip_skip": 2},
        )
        assert nuevo["description"] == "Gatita magica"
        assert nuevo["model"] == "SOL-ILv1"
        assert nuevo["trigger"] == "mist, white cat"
        assert nuevo["loras"] == [{"name": "mist-style", "strength": 0.8}]
        assert nuevo["negative"] == "blurry"
        assert nuevo["defaults"] == {"steps": 25, "cfg": 7.0, "clip_skip": 2}

    def test_strip_en_campos_de_texto(self, isolated_characters_fs):
        nuevo = characters.save_character(
            "  Mist  ",
            description="  desc  ",
            trigger="  trigger  ",
            negative="  neg  ",
        )
        assert nuevo["name"] == "Mist"
        assert nuevo["description"] == "desc"
        assert nuevo["trigger"] == "trigger"
        assert nuevo["negative"] == "neg"

    def test_nombre_duplicado_case_insensitive(self, isolated_characters_fs):
        characters.save_character("Moonfern")
        with pytest.raises(ValueError, match="already exists"):
            characters.save_character("moonfern")
        with pytest.raises(ValueError, match="already exists"):
            characters.save_character("MOONFERN")

    def test_nombre_duplicado_por_id_colapsado(self, isolated_characters_fs):
        characters.save_character("Note Hyra")
        with pytest.raises(ValueError, match="already exists"):
            characters.save_character("Note--Hyra")

    def test_id_vacio_lanza_value_error(self, isolated_characters_fs):
        # Bug equivalente al de styles: un nombre que colapsa a id="" no
        # debe poder persistirse.
        with pytest.raises(ValueError, match="id"):
            characters.save_character("@@@???", model="SOL-ILv1")
        # Disco intacto.
        assert characters._load_characters() == []

    def test_lora_sin_name_lanza_value_error(self, isolated_characters_fs):
        with pytest.raises(ValueError, match="non-empty 'name'"):
            characters.save_character("Test", loras=[{"name": "", "strength": 0.8}])

    def test_lora_sin_strength_lanza_value_error(self, isolated_characters_fs):
        with pytest.raises(ValueError, match="numeric 'strength'"):
            characters.save_character("Test", loras=[{"name": "x"}])

    def test_lora_strength_fuera_de_rango(self, isolated_characters_fs):
        with pytest.raises(ValueError, match=r"\[0\.1, 1\.5\]"):
            characters.save_character(
                "Test", loras=[{"name": "x", "strength": 0.05}]
            )
        with pytest.raises(ValueError, match=r"\[0\.1, 1\.5\]"):
            characters.save_character(
                "Test", loras=[{"name": "x", "strength": 1.6}]
            )

    def test_lora_strength_en_bordes(self, isolated_characters_fs):
        # 0.1 y 1.5 son valores validos (bordes inclusivos).
        borde_bajo = characters.save_character(
            "TestBajo", loras=[{"name": "x", "strength": 0.1}]
        )
        borde_alto = characters.save_character(
            "TestAlto", loras=[{"name": "x", "strength": 1.5}]
        )
        assert borde_bajo["loras"][0]["strength"] == 0.1
        assert borde_alto["loras"][0]["strength"] == 1.5

    def test_lora_no_es_dict_lanza_value_error(self, isolated_characters_fs):
        # list[str] a proposito: el validador tiene que rechazarlo.
        with pytest.raises(ValueError, match="must be a dict"):
            characters.save_character(
                "Test", loras=["not-a-dict"]  # type: ignore[arg-type]
            )

    def test_lora_strength_no_numerico_lanza_value_error(self, isolated_characters_fs):
        with pytest.raises(ValueError, match="numeric 'strength'"):
            characters.save_character(
                "Test", loras=[{"name": "x", "strength": "fuerte"}]
            )

    def test_defaults_clave_desconocida(self, isolated_characters_fs):
        with pytest.raises(ValueError, match="unknown defaults key 'foobar'"):
            characters.save_character("Test", defaults={"foobar": 1})

    def test_defaults_width_negativo(self, isolated_characters_fs):
        with pytest.raises(ValueError, match="must be a positive int"):
            characters.save_character("Test", defaults={"width": -1})

    def test_defaults_width_cero(self, isolated_characters_fs):
        with pytest.raises(ValueError, match="must be a positive int"):
            characters.save_character("Test", defaults={"width": 0})

    def test_defaults_steps_no_int(self, isolated_characters_fs):
        with pytest.raises(ValueError, match="must be a positive int"):
            characters.save_character("Test", defaults={"steps": 1.5})

    def test_defaults_cfg_negativo(self, isolated_characters_fs):
        with pytest.raises(ValueError, match="must be a positive float"):
            characters.save_character("Test", defaults={"cfg": -0.1})

    def test_defaults_clip_skip_fuera_de_rango(self, isolated_characters_fs):
        with pytest.raises(ValueError, match=r"\[1, 12\]"):
            characters.save_character("Test", defaults={"clip_skip": 0})
        with pytest.raises(ValueError, match=r"\[1, 12\]"):
            characters.save_character("Test", defaults={"clip_skip": 13})

    def test_defaults_clip_skip_en_bordes(self, isolated_characters_fs):
        ok_bajo = characters.save_character(
            "ClipB", defaults={"clip_skip": 1}
        )
        ok_alto = characters.save_character(
            "ClipA", defaults={"clip_skip": 12}
        )
        assert ok_bajo["defaults"]["clip_skip"] == 1
        assert ok_alto["defaults"]["clip_skip"] == 12


# ---------------------------------------------------------------------------
# list_characters / get_character
# ---------------------------------------------------------------------------


class TestListAndGet:
    def test_list_vacia_si_no_hay_archivo(self, isolated_characters_fs):
        assert characters.list_characters() == []

    def test_list_incluye_personajes_creados(self, isolated_characters_fs):
        characters.save_character("Moonfern")
        characters.save_character("Mist")
        resultado = characters.list_characters()
        ids = {c["id"] for c in resultado}
        assert ids == {"moonfern", "mist"}

    def test_get_existente(self, isolated_characters_fs):
        characters.save_character("Moonfern")
        c = characters.get_character("moonfern")
        assert c is not None
        assert c["name"] == "Moonfern"

    def test_get_inexistente_retorna_none(self, isolated_characters_fs):
        assert characters.get_character("fantasma") is None


# ---------------------------------------------------------------------------
# update_character
# ---------------------------------------------------------------------------


class TestUpdateCharacter:
    def test_actualiza_campos_simples(self, isolated_characters_fs):
        characters.save_character("Moonfern")
        actualizado = characters.update_character(
            "moonfern", trigger="moonfern, white hair", description="hero"
        )
        assert actualizado is not None
        assert actualizado["trigger"] == "moonfern, white hair"
        assert actualizado["description"] == "hero"

    def test_actualiza_loras(self, isolated_characters_fs):
        characters.save_character("Moonfern")
        actualizado = characters.update_character(
            "moonfern",
            loras=[{"name": "new-lora", "strength": 1.0}],
        )
        assert actualizado["loras"] == [{"name": "new-lora", "strength": 1.0}]

    def test_actualiza_defaults(self, isolated_characters_fs):
        characters.save_character("Moonfern")
        actualizado = characters.update_character(
            "moonfern", defaults={"steps": 30, "width": 768}
        )
        assert actualizado is not None
        assert actualizado["defaults"] == {"steps": 30, "width": 768}

    def test_actualizar_inexistente_retorna_none(self, isolated_characters_fs):
        assert characters.update_character("fantasma", trigger="x") is None

    def test_actualizar_con_lora_invalida_lanza_value_error(
        self, isolated_characters_fs
    ):
        characters.save_character("Moonfern")
        with pytest.raises(ValueError, match=r"\[0\.1, 1\.5\]"):
            characters.update_character(
                "moonfern", loras=[{"name": "x", "strength": 2.0}]
            )

    def test_actualizar_con_default_invalido_lanza_value_error(
        self, isolated_characters_fs
    ):
        characters.save_character("Moonfern")
        with pytest.raises(ValueError, match="unknown defaults key"):
            characters.update_character("moonfern", defaults={"x": 1})

    def test_re_etiquetar_nombre_no_cambia_id(self, isolated_characters_fs):
        # El id se preserva al re-etiquetar para no romper URLs.
        characters.save_character("Moonfern")
        actualizado = characters.update_character("moonfern", name="Moonfern v2")
        assert actualizado is not None
        assert actualizado["id"] == "moonfern"
        assert actualizado["name"] == "Moonfern v2"

    def test_re_etiquetar_con_nombre_duplicado_lanza_value_error(
        self, isolated_characters_fs
    ):
        characters.save_character("Moonfern")
        characters.save_character("Mist")
        with pytest.raises(ValueError, match="already exists"):
            characters.update_character("moonfern", name="Mist")


# ---------------------------------------------------------------------------
# delete_character
# ---------------------------------------------------------------------------


class TestDeleteCharacter:
    def test_existente_retorna_true_y_elimina(self, isolated_characters_fs):
        characters.save_character("Moonfern")
        assert characters.delete_character("moonfern") is True
        assert characters.get_character("moonfern") is None

    def test_inexistente_retorna_false(self, isolated_characters_fs):
        assert characters.delete_character("fantasma") is False

    def test_persiste_luego_de_eliminar(self, isolated_characters_fs):
        characters.save_character("Moonfern")
        characters.save_character("Mist")
        characters.delete_character("moonfern")
        ids = {c["id"] for c in characters.list_characters()}
        assert ids == {"mist"}


# ---------------------------------------------------------------------------
# Router: tests HTTP via TestClient.
# ---------------------------------------------------------------------------


class TestRouter:
    def test_list_vacia_retorna_200(self, client: TestClient, isolated_characters_fs):
        resp = client.get("/api/v1/characters")
        assert resp.status_code == 200
        assert resp.json() == {"characters": []}

    def test_post_crea_y_retorna_201(self, client: TestClient, isolated_characters_fs):
        resp = client.post(
            "/api/v1/characters",
            json={"name": "Moonfern"},
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["id"] == "moonfern"
        assert data["name"] == "Moonfern"
        assert data["loras"] == []

    def test_get_existente_retorna_200(self, client: TestClient, isolated_characters_fs):
        client.post("/api/v1/characters", json={"name": "Moonfern"})
        resp = client.get("/api/v1/characters/moonfern")
        assert resp.status_code == 200
        assert resp.json()["name"] == "Moonfern"

    def test_get_inexistente_retorna_404(self, client: TestClient, isolated_characters_fs):
        resp = client.get("/api/v1/characters/fantasma")
        assert resp.status_code == 404
        assert "not found" in resp.json()["detail"]

    def test_put_actualiza_existente_retorna_200(
        self, client: TestClient, isolated_characters_fs
    ):
        client.post("/api/v1/characters", json={"name": "Moonfern"})
        resp = client.put(
            "/api/v1/characters/moonfern",
            json={"trigger": "moonfern, white hair"},
        )
        assert resp.status_code == 200
        assert resp.json()["trigger"] == "moonfern, white hair"

    def test_put_inexistente_retorna_404(
        self, client: TestClient, isolated_characters_fs
    ):
        resp = client.put(
            "/api/v1/characters/fantasma",
            json={"trigger": "x"},
        )
        assert resp.status_code == 404

    def test_put_con_lora_invalida_retorna_400(
        self, client: TestClient, isolated_characters_fs
    ):
        client.post("/api/v1/characters", json={"name": "Moonfern"})
        resp = client.put(
            "/api/v1/characters/moonfern",
            json={"loras": [{"name": "x", "strength": 2.0}]},
        )
        assert resp.status_code == 400

    def test_put_con_default_invalido_retorna_400(
        self, client: TestClient, isolated_characters_fs
    ):
        client.post("/api/v1/characters", json={"name": "Moonfern"})
        resp = client.put(
            "/api/v1/characters/moonfern",
            json={"defaults": {"foobar": 1}},
        )
        assert resp.status_code == 400

    def test_delete_existente_retorna_200(
        self, client: TestClient, isolated_characters_fs
    ):
        client.post("/api/v1/characters", json={"name": "Moonfern"})
        resp = client.delete("/api/v1/characters/moonfern")
        assert resp.status_code == 200
        assert resp.json() == {"deleted": "moonfern"}

    def test_delete_inexistente_retorna_404(
        self, client: TestClient, isolated_characters_fs
    ):
        resp = client.delete("/api/v1/characters/fantasma")
        assert resp.status_code == 404

    def test_post_duplicado_retorna_400(
        self, client: TestClient, isolated_characters_fs
    ):
        client.post("/api/v1/characters", json={"name": "Moonfern"})
        resp = client.post("/api/v1/characters", json={"name": "Moonfern"})
        assert resp.status_code == 400

    def test_post_nombre_vacio_retorna_422(
        self, client: TestClient, isolated_characters_fs
    ):
        resp = client.post("/api/v1/characters", json={"name": ""})
        # El router corta con 422 antes de llegar al servicio: name no puede
        # ser vacio en el payload. Pydantic tambien lo bloquea con min_length=1.
        assert resp.status_code == 422

    def test_post_lora_invalida_retorna_400(
        self, client: TestClient, isolated_characters_fs
    ):
        resp = client.post(
            "/api/v1/characters",
            json={
                "name": "Moonfern",
                "loras": [{"name": "x", "strength": 5.0}],
            },
        )
        assert resp.status_code == 400

    def test_post_defaults_invalido_retorna_400(
        self, client: TestClient, isolated_characters_fs
    ):
        resp = client.post(
            "/api/v1/characters",
            json={
                "name": "Moonfern",
                "defaults": {"clip_skip": 99},
            },
        )
        assert resp.status_code == 400

    def test_post_id_vacio_lanza_400(
        self, client: TestClient, isolated_characters_fs
    ):
        resp = client.post("/api/v1/characters", json={"name": "@@@"})
        assert resp.status_code == 400