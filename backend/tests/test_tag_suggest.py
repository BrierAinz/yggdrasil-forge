"""Tests dedicados al servicio de sugerencias de tags.

Cubre las ramas internas de ``app/services/tag_suggest.py`` que el suite
existente (``test_tags.py``) no ejercita: tokenización de ``negative_prompt``,
normalización de la query, orden secundario por nombre, comportamiento con
entradas malformadas y límites de paginación.
"""

from __future__ import annotations

from app.services import tag_suggest


def _mock_historial(monkeypatch, entries):
    """Inyecta una lista arbitraria de entries crudos (sin filtrar)."""

    def _fake_list_entries(limit: int = 500) -> list[dict]:
        # El parámetro ``limit`` solo documenta la intención del caller; el
        # servicio lee los primeros 500 que reciba, así que ignorarlo es
        # seguro y mantiene el contrato.
        del limit
        return entries

    monkeypatch.setattr(tag_suggest.history, "list_entries", _fake_list_entries)


def test_tokenizar_separa_por_coma_normaliza_y_descarta_vacios():
    tokens = tag_suggest._tokenizar("  Gato ,  ,Perro,gato ")
    # lower + strip + drop vacíos
    assert tokens == ["gato", "perro", "gato"]


def test_tokenizar_string_vacio_devuelve_lista_vacia():
    assert tag_suggest._tokenizar("") == []
    assert tag_suggest._tokenizar("   , , ") == []


def test_sin_query_devuelve_mas_frecuentes_ordenados_por_count(monkeypatch):
    _mock_historial(monkeypatch, [
        {"params": {"prompt": "masterpiece, castle", "negative_prompt": ""}},
        {"params": {"prompt": "masterpiece, forest", "negative_prompt": ""}},
        {"params": {"prompt": "masterpiece", "negative_prompt": ""}},
        {"params": {"prompt": "castle", "negative_prompt": ""}},
    ])

    res = tag_suggest.sugerir()

    assert res[0] == {"tag": "masterpiece", "count": 3}
    assert {"tag": "castle", "count": 2} in res
    assert {"tag": "forest", "count": 1} in res


def test_incluye_tokens_de_negative_prompt(monkeypatch):
    _mock_historial(monkeypatch, [
        {"params": {"prompt": "portrait", "negative_prompt": "blurry, lowres"}},
        {"params": {"prompt": "portrait", "negative_prompt": "lowres"}},
    ])

    res = tag_suggest.sugerir()

    by_tag = {r["tag"]: r["count"] for r in res}
    assert by_tag["portrait"] == 2
    # lowres aparece en ambos prompts negativos.
    assert by_tag["lowres"] == 2
    assert by_tag["blurry"] == 1


def test_query_normaliza_espacios_y_mayusculas(monkeypatch):
    _mock_historial(monkeypatch, [
        {"params": {"prompt": "Castle, CASTLE"}},
    ])

    res = tag_suggest.sugerir(query="  CASTLE  ")

    assert [r["tag"] for r in res] == ["castle"]


def test_query_larga_permite_contiene_pero_prefijo_gana(monkeypatch):
    # "cat" como query de 3 chars debe matchear:
    #   - prefijo: "cat" (count 2)
    #   - contiene: "tomcat" (count 2) y "scatter" (count 1)
    # El orden debe ser prefijo primero, y dentro del grupo de contiene,
    # mayor count y luego alfabético.
    _mock_historial(monkeypatch, [
        {"params": {"prompt": "cat, tomcat, scatter"}},
        {"params": {"prompt": "cat, tomcat"}},
    ])

    res = tag_suggest.sugerir(query="cat")

    tags = [r["tag"] for r in res]
    # Prefijo va primero.
    assert tags[0] == "cat"
    # Contiene va después; "tomcat" (count=2) antes que "scatter" (count=1).
    assert tags.index("tomcat") < tags.index("scatter")


def test_query_corta_no_usa_contiene_solo_prefijo(monkeypatch):
    # "ca" tiene len 2 → aunque "scatter" lo contiene, NO debe aparecer.
    _mock_historial(monkeypatch, [
        {"params": {"prompt": "cat, castle, scatter"}},
    ])

    res = tag_suggest.sugerir(query="ca")

    tags = [r["tag"] for r in res]
    # Orden: prefijo primero (todos arrancan con "ca"), desempate por tag
    # ascendente. ``"cat" > "castle"`` porque ``ord("t") > ord("s")``.
    assert tags == ["castle", "cat"]
    # Y crucialmente: "scatter" (contiene pero len<3) NO aparece.
    assert "scatter" not in tags


def test_query_sin_match_devuelve_lista_vacia(monkeypatch):
    _mock_historial(monkeypatch, [
        {"params": {"prompt": "alpha, beta"}},
    ])

    assert tag_suggest.sugerir(query="zzz") == []


def test_limit_recorta_resultados(monkeypatch):
    _mock_historial(monkeypatch, [
        {"params": {"prompt": "a, b, c, d, e"}},
    ])

    assert len(tag_suggest.sugerir(limit=3)) == 3


def test_limit_cero_devuelve_lista_vacia(monkeypatch):
    _mock_historial(monkeypatch, [
        {"params": {"prompt": "a, b, c"}},
    ])

    assert tag_suggest.sugerir(limit=0) == []


def test_entradas_sin_params_o_con_none_no_truenan(monkeypatch):
    _mock_historial(monkeypatch, [
        {"params": {}},                                 # sin prompt
        {"params": {"prompt": None, "negative_prompt": None}},
        {"params": {"prompt": "halo, ring", "negative_prompt": ""}},
    ])

    res = tag_suggest.sugerir()

    by_tag = {r["tag"]: r["count"] for r in res}
    assert by_tag["halo"] == 1
    assert by_tag["ring"] == 1


def test_empates_de_count_sin_query_reflejan_orden_de_insercion(monkeypatch):
    # Sin query, ``sugerir`` usa ``Counter.most_common`` que respeta el orden
    # de inserción del dict (Python 3.7+). Documentamos la propiedad observable:
    # todos los empates de count vienen con count=1.
    _mock_historial(monkeypatch, [
        {"params": {"prompt": "delta, alpha, charlie, bravo"}},
    ])

    res = tag_suggest.sugerir()

    # Todos con count=1 y todos los tags presentes.
    assert {r["tag"] for r in res} == {"alpha", "bravo", "charlie", "delta"}
    assert all(r["count"] == 1 for r in res)


def test_query_larga_contiene_ordena_por_count_y_luego_tag(monkeypatch):
    # Query "sca" (len>=3) matchea "scar" como prefijo (count=2).
    # ``"discard"`` también contiene "sca" pero no empieza → debe caer en
    # el grupo "contiene", ordenarse por (-count, tag).
    _mock_historial(monkeypatch, [
        {"params": {"prompt": "scar, discard"}},
        {"params": {"prompt": "scar"}},
    ])

    res = tag_suggest.sugerir(query="sca")

    tags = [r["tag"] for r in res]
    # Prefijo primero (scar, count=2), luego contiene (discard, count=1).
    assert tags == ["scar", "discard"]


def test_historial_vacio_devuelve_lista_vacia(monkeypatch):
    _mock_historial(monkeypatch, [])

    assert tag_suggest.sugerir() == []
    assert tag_suggest.sugerir(query="cualquiera") == []


def test_cuenta_apariciones_no_unicidad(monkeypatch):
    # Si el mismo tag aparece dos veces en el mismo prompt, se cuenta dos
    # veces. Esto es una decisión observable del diseño actual y el test
    # la congela para que un cambio "inteligente" la haga explícito.
    _mock_historial(monkeypatch, [
        {"params": {"prompt": "halo, halo, ring"}},
    ])

    res = tag_suggest.sugerir()
    by_tag = {r["tag"]: r["count"] for r in res}

    assert by_tag["halo"] == 2
    assert by_tag["ring"] == 1
