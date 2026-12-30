"""Tests unitarios del modulo app/services/styles.py.

Amplia ``tests/test_styles.py`` (que cubre el flujo HTTP) con cobertura
directa del modulo: generacion de ids, casos del filesystem, colisiones,
validacion de campos y proteccion de builtins.

Aislamos ``DATA_DIR``/``STYLES_FILE`` con ``monkeypatch`` para no tocar
nunca ``data/styles.json``.
"""

from __future__ import annotations

import json

import pytest

from app.services import styles


@pytest.fixture
def isolated_styles_fs(monkeypatch, tmp_path):
    """Redirige ``DATA_DIR`` y ``STYLES_FILE`` a un tmp_path. Crea los
    padres porque ``Path.write_text`` no los crea."""
    target_dir = tmp_path / "data"
    target_file = target_dir / "styles.json"
    target_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(styles, "DATA_DIR", target_dir)
    monkeypatch.setattr(styles, "STYLES_FILE", target_file)
    return target_file


# ---------------------------------------------------------------------------
# _generate_id
# ---------------------------------------------------------------------------


class TestGenerateId:
    def test_basico_kebab_case(self):
        assert styles._generate_id("Mi Estilo") == "mi-estilo"

    def test_strip_espacios_extremos(self):
        assert styles._generate_id("  Espacios  ") == "espacios"

    def test_colapsa_espacios_multiples(self):
        assert styles._generate_id("Multi    espacio") == "multi-espacio"

    def test_colapsa_guiones_multiples(self):
        assert styles._generate_id("a---b") == "a-b"

    def test_colapsa_mezcla_espacios_y_guiones(self):
        assert styles._generate_id("a - - b") == "a-b"

    def test_caracteres_especiales_se_filtran(self):
        # ?, !, @, # son no-\w y no son '-' ni '\s', se eliminan.
        assert styles._generate_id("???Style!!!") == "style"

    def test_slashes_y_backslashes_se_filtran(self):
        assert styles._generate_id("a/b\\c") == "abc"

    def test_caracteres_unicode_se_conservan(self):
        # \w en Python 3 sin flag ASCII matchea letras unicode (acentos, eñe).
        # Documenta el contrato actual: los acentos pasan al id.
        assert styles._generate_id("Acentos áéíóú ñ") == "acentos-áéíóú-ñ"

    def test_nombre_largo_truncado_a_32(self):
        id_generado = styles._generate_id("a" * 40)
        assert len(id_generado) == 32

    def test_nombre_vacio_retorna_string_vacio(self):
        # Edge case: un nombre vacio produce id="" → colision con cualquier
        # otro nombre que tambien colapse a vacio.
        assert styles._generate_id("") == ""

    def test_solo_caracteres_invalidos_retorna_string_vacio(self):
        assert styles._generate_id("???@@@###") == ""

    def test_solo_guiones_normaliza_a_un_guion(self):
        # "---" se colapsa a un solo guion via [-\s]+.
        assert styles._generate_id("---") == "-"

    def test_numeros_se_conservan(self):
        assert styles._generate_id("Style 2D") == "style-2d"

    def test_underscore_se_conserva(self):
        assert styles._generate_id("mi_estilo_v2") == "mi_estilo_v2"


# ---------------------------------------------------------------------------
# _load_styles: comportamiento del filesystem
# ---------------------------------------------------------------------------


class TestLoadStyles:
    def test_archivo_inexistente_crea_builtins(self, isolated_styles_fs):
        assert not isolated_styles_fs.exists()
        resultado = styles._load_styles()
        assert len(resultado) == len(styles.BUILTIN_STYLES)
        assert isolated_styles_fs.exists()

    def test_archivo_json_invalido_se_restaura(self, isolated_styles_fs):
        isolated_styles_fs.write_text("{ no es json valido", encoding="utf-8")
        resultado = styles._load_styles()
        assert len(resultado) == len(styles.BUILTIN_STYLES)
        # El archivo quedo reescrito con builtins validos.
        en_disco = json.loads(isolated_styles_fs.read_text(encoding="utf-8"))
        assert isinstance(en_disco, list)
        assert len(en_disco) == len(styles.BUILTIN_STYLES)

    def test_json_no_lista_se_restaura(self, isolated_styles_fs):
        isolated_styles_fs.write_text('{"estilo": "x"}', encoding="utf-8")
        resultado = styles._load_styles()
        assert len(resultado) == len(styles.BUILTIN_STYLES)

    def test_json_string_se_restaura(self, isolated_styles_fs):
        isolated_styles_fs.write_text('"solo un string"', encoding="utf-8")
        resultado = styles._load_styles()
        assert len(resultado) == len(styles.BUILTIN_STYLES)

    def test_json_lista_vacia_no_se_restaura(self, isolated_styles_fs):
        # Si la lista existe pero esta vacia, _load_styles respeta el estado
        # y devuelve [] sin reescribir builtins. Documenta el contrato.
        isolated_styles_fs.write_text("[]", encoding="utf-8")
        resultado = styles._load_styles()
        assert resultado == []
        # El archivo sigue siendo [] (no se sobreescribio).
        assert json.loads(isolated_styles_fs.read_text(encoding="utf-8")) == []

    def test_json_valido_se_retorna_tal_cual(self, isolated_styles_fs):
        estilos_persistidos = [
            {
                "id": "custom-x",
                "name": "Custom X",
                "positive_suffix": "x",
                "negative": "",
                "description": "",
                "builtin": False,
            }
        ]
        isolated_styles_fs.write_text(
            json.dumps(estilos_persistidos), encoding="utf-8"
        )
        resultado = styles._load_styles()
        assert resultado == estilos_persistidos

    def test_builtins_persistidos_se_cargan(self, isolated_styles_fs):
        # El usuario conserva una copia previa con solo 2 builtins.
        subset = styles.BUILTIN_STYLES[:2]
        isolated_styles_fs.write_text(json.dumps(subset), encoding="utf-8")
        resultado = styles._load_styles()
        assert [s["id"] for s in resultado] == ["cinematic", "photoreal"]


# ---------------------------------------------------------------------------
# _save_styles
# ---------------------------------------------------------------------------


class TestSaveStyles:
    def test_persiste_con_indent_dos_y_ensure_ascii_false(
        self, isolated_styles_fs
    ):
        estilos = [
            {
                "id": "x",
                "name": "x",
                "positive_suffix": "ñoño",  # acentos
                "negative": "",
                "description": "",
                "builtin": False,
            }
        ]
        styles._save_styles(estilos)
        contenido = isolated_styles_fs.read_text(encoding="utf-8")
        # ensure_ascii=False → acentos literales.
        assert '"ñoño"' in contenido
        # indent=2 → dos espacios.
        assert '  "id"' in contenido
        # JSON valido round-trip.
        assert json.loads(contenido) == estilos


# ---------------------------------------------------------------------------
# save_style
# ---------------------------------------------------------------------------


class TestSaveStyle:
    def test_crea_persiste_y_retorna(self, isolated_styles_fs):
        estilos_previos = styles._load_styles()
        nuevo = styles.save_style(
            "Custom Estilo", "pos", "neg", "desc"
        )
        assert nuevo["id"] == "custom-estilo"
        assert nuevo["name"] == "Custom Estilo"
        assert nuevo["builtin"] is False
        assert nuevo["positive_suffix"] == "pos"
        # Persistio correctamente.
        en_disco = json.loads(isolated_styles_fs.read_text(encoding="utf-8"))
        ids = {e["id"] for e in en_disco}
        assert "custom-estilo" in ids
        # Los builtins siguen presentes.
        ids_builtins = {e["id"] for e in estilos_previos}
        assert ids_builtins.issubset(ids)

    def test_strip_espacios_en_todos_los_campos(self, isolated_styles_fs):
        nuevo = styles.save_style(
            "  Custom  ",
            "  pos  ",
            "  neg  ",
            "  desc  ",
        )
        assert nuevo["name"] == "Custom"
        assert nuevo["positive_suffix"] == "pos"
        assert nuevo["negative"] == "neg"
        assert nuevo["description"] == "desc"

    def test_campos_por_defecto_vacios(self, isolated_styles_fs):
        nuevo = styles.save_style("Solo Pos", "pos")
        assert nuevo["negative"] == ""
        assert nuevo["description"] == ""

    def test_nombre_duplicado_por_nombre_case_insensitive(
        self, isolated_styles_fs
    ):
        styles.save_style("Mi Estilo", "pos")
        with pytest.raises(ValueError, match="already exists"):
            styles.save_style("mi estilo", "pos")
        with pytest.raises(ValueError, match="already exists"):
            styles.save_style("MI ESTILO", "pos")

    def test_nombre_duplicado_por_id(self, isolated_styles_fs):
        # 'Mi Estilo' y 'Mi--Estilo' generan el mismo id "mi-estilo".
        styles.save_style("Mi Estilo", "pos")
        with pytest.raises(ValueError, match="already exists"):
            styles.save_style("Mi--Estilo", "pos2")

    def test_persiste_tras_duplicado_fallido(self, isolated_styles_fs):
        # Si el duplicado falla, el estilo original debe seguir persistido.
        styles.save_style("Original", "pos-original")
        with pytest.raises(ValueError):
            styles.save_style("Original", "pos-nuevo")
        # Re-leemos del disco.
        estilos = styles._load_styles()
        originales = [e for e in estilos if e["id"] == "original"]
        assert len(originales) == 1
        assert originales[0]["positive_suffix"] == "pos-original"

    def test_id_truncado_a_32_caracteres(self, isolated_styles_fs):
        nombre_largo = "a" * 60
        nuevo = styles.save_style(nombre_largo, "pos")
        assert len(nuevo["id"]) == 32

    def test_no_permite_sobreescribir_builtin_por_nombre(
        self, isolated_styles_fs
    ):
        for builtin in styles.BUILTIN_STYLES:
            with pytest.raises(ValueError, match="already exists"):
                styles.save_style(builtin["name"], "x")

    def test_save_style_con_id_vacio_lanza_value_error(
        self, isolated_styles_fs
    ):
        # Bug: nombres compuestos solo de caracteres no-\w (ej. "@@@", "???")
        # colapan a id="" via _generate_id. Antes el módulo aceptaba guardar
        # un estilo con id="" y luego bloqueaba cualquier otro nombre que
        # también colapsara a vacío (todos matcheaban por s["id"] == ""),
        # dejando un estilo huérfano que el router no puede borrar por URL.
        # Contrato: un estilo sin id utilizable no debe poder persistirse.
        with pytest.raises(ValueError, match="id"):
            styles.save_style("@@@???", "pos")
        with pytest.raises(ValueError, match="id"):
            styles.save_style("###!!!", "pos")
        # El archivo no debe contener estilos con id vacío.
        en_disco = json.loads(isolated_styles_fs.read_text(encoding="utf-8"))
        assert all(e["id"] != "" for e in en_disco)

    def test_save_style_con_id_vacio_no_persiste_si_falla(
        self, isolated_styles_fs
    ):
        # Si el rechazo ocurre ANTES de _save_styles, el disco queda como
        # estaba. Documenta el contrato: no se hace append + rollback parcial.
        estilos_previos = styles._load_styles()
        with pytest.raises(ValueError):
            styles.save_style("@@@", "pos")
        estilos_post = styles._load_styles()
        assert estilos_post == estilos_previos


# ---------------------------------------------------------------------------
# delete_style
# ---------------------------------------------------------------------------


class TestDeleteStyle:
    def test_builtin_retorna_false(self, isolated_styles_fs):
        # Inicialmente los builtins estan en disco.
        estilos = styles._load_styles()
        assert any(s["builtin"] for s in estilos)
        for builtin in styles.BUILTIN_STYLES:
            assert styles.delete_style(builtin["id"]) is False
        # Los builtins siguen en disco.
        estilos_post = styles._load_styles()
        assert any(s["builtin"] for s in estilos_post)

    def test_custom_existente_retorna_true_y_elimina(
        self, isolated_styles_fs
        ):
        styles.save_style("Custom A", "pos")
        assert styles.delete_style("custom-a") is True
        estilos = styles._load_styles()
        assert all(e["id"] != "custom-a" for e in estilos)

    def test_id_inexistente_retorna_false(self, isolated_styles_fs):
        assert styles.delete_style("fantasma_total") is False

    def test_persiste_luego_de_eliminar(self, isolated_styles_fs):
        styles.save_style("Custom A", "pos-a")
        styles.save_style("Custom B", "pos-b")
        styles.delete_style("custom-a")
        estilos = styles._load_styles()
        ids = {e["id"] for e in estilos}
        assert "custom-a" not in ids
        assert "custom-b" in ids


# ---------------------------------------------------------------------------
# list_styles
# ---------------------------------------------------------------------------


class TestListStyles:
    def test_incluye_builtins_al_inicio(self, isolated_styles_fs):
        estilos = styles.list_styles()
        # Todos los builtins del modulo deberian estar.
        ids_builtin = {s["id"] for s in styles.BUILTIN_STYLES}
        ids_resultado = {s["id"] for s in estilos}
        assert ids_builtin.issubset(ids_resultado)

    def test_devuelve_lista_no_none(self, isolated_styles_fs):
        assert isinstance(styles.list_styles(), list)

    def test_cada_estilo_tiene_campos_esperados(self, isolated_styles_fs):
        estilos = styles.list_styles()
        campos_esperados = {
            "id",
            "name",
            "positive_suffix",
            "negative",
            "description",
            "builtin",
        }
        for estilo in estilos:
            assert campos_esperados.issubset(estilo.keys())
