"""Tests del servicio de presets/workflows de ComfyUI.

Aislamos ``CUSTOM_DIR`` con ``monkeypatch`` para no tocar nunca
``data/workflows``. ``BUILTIN_DIR`` se conserva
porque los JSON de ``app/workflows`` son el contrato real que ``list_workflows``
y ``get_workflow`` exponen al router.
"""

from __future__ import annotations

import json

import pytest

from app.services import workflow_presets


@pytest.fixture
def isolated_custom_dir(monkeypatch, tmp_path):
    """Redirige ``CUSTOM_DIR`` a un tmp_path. Para los tests que escriben
    archivos custom antes de invocar la función bajo test, el directorio
    destino queda creado (es lo que pasaría en producción: el usuario ya
    ejecutó la app alguna vez y el dir existe)."""
    target = tmp_path / "data" / "workflows"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(workflow_presets, "CUSTOM_DIR", target)
    return target


@pytest.fixture
def missing_custom_dir(monkeypatch, tmp_path):
    """Variante: el directorio NO existe, para verificar que la función
    bajo test lo crea si hace falta."""
    target = tmp_path / "data" / "workflows"
    target.parent.mkdir(parents=True, exist_ok=True)
    assert not target.exists()
    monkeypatch.setattr(workflow_presets, "CUSTOM_DIR", target)
    return target


# ---------------------------------------------------------------------------
# _has_placeholders
# ---------------------------------------------------------------------------


class TestHasPlaceholders:
    def test_true_con_mustache(self):
        assert workflow_presets._has_placeholders("hola {{name}} mundo") is True

    def test_true_multiples_placeholders(self):
        assert workflow_presets._has_placeholders("{{a}} y {{b}}") is True

    def test_false_sin_mustache(self):
        assert workflow_presets._has_placeholders("texto plano") is False

    def test_false_con_llaves_sencillas(self):
        # Una sola llave no es un placeholder mustache.
        assert workflow_presets._has_placeholders("json { a: 1 }") is False

    def test_false_string_vacio(self):
        assert workflow_presets._has_placeholders("") is False

    def test_true_solo_apertura(self):
        # El detector solo busca '{{', no valida que esté cerrado.
        # Documenta el contrato actual.
        assert workflow_presets._has_placeholders("texto {{ roto") is True


# ---------------------------------------------------------------------------
# list_workflows
# ---------------------------------------------------------------------------


class TestListWorkflows:
    def test_devuelve_builtins_incluso_sin_custom(self, isolated_custom_dir):
        resultado = workflow_presets.list_workflows()
        nombres = {w["name"] for w in resultado}
        assert workflow_presets.BUILTIN_NAMES.issubset(nombres)
        for wf in resultado:
            assert wf["builtin"] is True

    def test_builtins_van_antes_que_custom(self, isolated_custom_dir):
        (isolated_custom_dir / "zzz_ultimo.json").write_text('{"x":1}', encoding="utf-8")
        (isolated_custom_dir / "aaa_primero.json").write_text('{"x":1}', encoding="utf-8")

        resultado = workflow_presets.list_workflows()
        nombres = [w["name"] for w in resultado]

        idx_ultimo_builtin = max(
            nombres.index(n) for n in nombres if n in workflow_presets.BUILTIN_NAMES
        )
        idx_aaa = nombres.index("aaa_primero")
        idx_zzz = nombres.index("zzz_ultimo")
        assert idx_ultimo_builtin < idx_aaa < idx_zzz

    def test_crea_custom_dir_si_no_existe(self, missing_custom_dir):
        assert not missing_custom_dir.exists()
        resultado = workflow_presets.list_workflows()
        assert missing_custom_dir.exists()
        assert all(w["builtin"] for w in resultado)

    def test_detecta_placeholders_en_custom(self, isolated_custom_dir):
        (isolated_custom_dir / "con_ph.json").write_text(
            '{"n":"{{prompt}}"}', encoding="utf-8"
        )
        (isolated_custom_dir / "sin_ph.json").write_text(
            '{"n":"fijo"}', encoding="utf-8"
        )
        resultado = {w["name"]: w for w in workflow_presets.list_workflows()}
        assert resultado["con_ph"]["has_placeholders"] is True
        assert resultado["sin_ph"]["has_placeholders"] is False

    def test_custom_tiene_flag_builtin_false(self, isolated_custom_dir):
        (isolated_custom_dir / "mi_wf.json").write_text('{}', encoding="utf-8")
        resultado = workflow_presets.list_workflows()
        custom = next(w for w in resultado if w["name"] == "mi_wf")
        assert custom["builtin"] is False

    def test_no_incluye_archivos_no_json(self, isolated_custom_dir):
        # El glob es *.json; un .txt no debe aparecer.
        (isolated_custom_dir / "ignorar.txt").write_text("hola", encoding="utf-8")
        nombres = {w["name"] for w in workflow_presets.list_workflows()}
        assert "ignorar" not in nombres


# ---------------------------------------------------------------------------
# get_workflow
# ---------------------------------------------------------------------------


class TestGetWorkflow:
    def test_builtin_existente_devuelve_contenido(self):
        wf = workflow_presets.get_workflow("txt2img_base")
        assert wf is not None
        assert wf["name"] == "txt2img_base"
        assert wf["builtin"] is True
        # Devuelve el contenido crudo (string). Puede tener placeholders
        # mustache sin parsear; el router es quien decide si json.loads.
        assert isinstance(wf["content"], str)
        assert len(wf["content"]) > 0

    def test_custom_existente_devuelve_contenido(self, isolated_custom_dir):
        graph = {"1": {"class_type": "X"}}
        (isolated_custom_dir / "mi_wf.json").write_text(
            json.dumps(graph), encoding="utf-8"
        )
        wf = workflow_presets.get_workflow("mi_wf")
        assert wf is not None
        assert wf["builtin"] is False
        assert json.loads(wf["content"]) == graph

    def test_inexistente_devuelve_none(self, isolated_custom_dir):
        assert workflow_presets.get_workflow("fantasma_total") is None

    def test_builtin_gana_sobre_custom_colision(self, isolated_custom_dir):
        # Aunque save_workflow lo bloquea, si alguien deja un .json custom con
        # el mismo nombre que un builtin en disco, get_workflow devuelve el
        # builtin. Documenta el contrato de prioridad.
        builtin_path = workflow_presets._builtin_path("txt2img_base")
        contenido_builtin_real = builtin_path.read_text(encoding="utf-8")
        (isolated_custom_dir / "txt2img_base.json").write_text(
            '{"intruso": true}', encoding="utf-8"
        )
        wf = workflow_presets.get_workflow("txt2img_base")
        assert wf["builtin"] is True
        assert wf["content"] == contenido_builtin_real


# ---------------------------------------------------------------------------
# save_workflow
# ---------------------------------------------------------------------------


class TestSaveWorkflow:
    def test_guarda_json_con_indent_dos(self, isolated_custom_dir):
        graph = {"1": {"class_type": "SaveImage", "inputs": {"filename_prefix": "x"}}}
        resultado = workflow_presets.save_workflow("mi_wf", graph)
        en_disco = json.loads(
            (isolated_custom_dir / "mi_wf.json").read_text(encoding="utf-8")
        )
        assert en_disco == graph
        # La indentación debe ser 2 espacios (consistente con el módulo).
        contenido = (isolated_custom_dir / "mi_wf.json").read_text(encoding="utf-8")
        assert '  "1"' in contenido
        assert resultado["name"] == "mi_wf"
        assert resultado["builtin"] is False

    def test_crea_custom_dir_si_no_existe(self, missing_custom_dir):
        assert not missing_custom_dir.exists()
        workflow_presets.save_workflow("nuevo", {"x": 1})
        assert missing_custom_dir.exists()

    def test_nombre_invalido_con_espacios(self, isolated_custom_dir):
        with pytest.raises(ValueError, match="invalid workflow name"):
            workflow_presets.save_workflow("con espacio", {"x": 1})

    def test_nombre_invalido_con_caracteres_especiales(self, isolated_custom_dir):
        for malo in ["con/slash", "con.punto", "ñandú", "con*asterisco", ""]:
            with pytest.raises(ValueError, match="invalid workflow name"):
                workflow_presets.save_workflow(malo, {"x": 1})

    def test_nombre_vacio(self, isolated_custom_dir):
        with pytest.raises(ValueError, match="invalid workflow name"):
            workflow_presets.save_workflow("", {"x": 1})

    def test_nombre_demasia_largo(self, isolated_custom_dir):
        # 51 caracteres excede el límite del regex.
        with pytest.raises(ValueError, match="invalid workflow name"):
            workflow_presets.save_workflow("a" * 51, {"x": 1})

    def test_nombre_limite_50_caracteres_acepta(self, isolated_custom_dir):
        # 50 caracteres justo debe pasar.
        nombre = "a" * 50
        resultado = workflow_presets.save_workflow(nombre, {"x": 1})
        assert resultado["name"] == nombre

    def test_nombre_con_guion_bajo_y_guion(self, isolated_custom_dir):
        workflow_presets.save_workflow("mi-workflow_1", {"x": 1})
        assert (isolated_custom_dir / "mi-workflow_1.json").exists()

    def test_no_permite_sobrescribir_builtin(self, isolated_custom_dir):
        for builtin in workflow_presets.BUILTIN_NAMES:
            with pytest.raises(ValueError, match="cannot overwrite builtin"):
                workflow_presets.save_workflow(builtin, {"x": 1})
            # El archivo builtin real no debe haber sido tocado.
            assert (workflow_presets.BUILTIN_DIR / f"{builtin}.json").exists()

    def test_sobrescribe_custom_existente(self, isolated_custom_dir):
        workflow_presets.save_workflow("repe", {"v": 1})
        workflow_presets.save_workflow("repe", {"v": 2})
        en_disco = json.loads(
            (isolated_custom_dir / "repe.json").read_text(encoding="utf-8")
        )
        assert en_disco == {"v": 2}

    def test_graph_no_serializable_lanza_typeerror(self, isolated_custom_dir):
        # set no es JSON-serializable.
        with pytest.raises(TypeError):
            workflow_presets.save_workflow("malo", {"k": {1, 2, 3}})


# ---------------------------------------------------------------------------
# delete_workflow
# ---------------------------------------------------------------------------


class TestDeleteWorkflow:
    def test_builtin_retorna_false_y_no_toca_archivo(self):
        builtin_path = workflow_presets._builtin_path("txt2img_base")
        assert builtin_path.exists()
        resultado = workflow_presets.delete_workflow("txt2img_base")
        assert resultado is False
        # El archivo real del builtin sigue ahí.
        assert builtin_path.exists()

    def test_custom_existente_retorna_true_y_borra(self, isolated_custom_dir):
        (isolated_custom_dir / "borrame.json").write_text("{}", encoding="utf-8")
        assert workflow_presets.delete_workflow("borrame") is True
        assert not (isolated_custom_dir / "borrame.json").exists()

    def test_custom_inexistente_retorna_false(self, isolated_custom_dir):
        assert workflow_presets.delete_workflow("nunca_existi") is False

    def test_builtin_con_archivo_colisionante_en_custom(self, isolated_custom_dir):
        # Aunque save_workflow lo impide, si el archivo está físicamente en
        # CUSTOM_DIR con nombre builtin, delete_workflow debe respetar la
        # protección builtin (no borrar) y no tocar el archivo custom.
        (isolated_custom_dir / "txt2img_base.json").write_text(
            '{"intruso": true}', encoding="utf-8"
        )
        assert workflow_presets.delete_workflow("txt2img_base") is False
        assert (isolated_custom_dir / "txt2img_base.json").exists()
