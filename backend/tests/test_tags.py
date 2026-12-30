"""Tests de sugerencias de tags."""

from app.services import tag_suggest


def _mock_historial(monkeypatch, prompts):
    entries = [{"params": {"prompt": p, "negative_prompt": ""}} for p in prompts]
    monkeypatch.setattr(tag_suggest.history, "list_entries", lambda limit=500: entries)


def test_frecuencia_ordena(monkeypatch):
    _mock_historial(monkeypatch, [
        "masterpiece, best quality, castle",
        "masterpiece, forest",
        "masterpiece, best quality",
    ])
    res = tag_suggest.sugerir()
    assert res[0] == {"tag": "masterpiece", "count": 3}
    assert res[1] == {"tag": "best quality", "count": 2}


def test_prefijo_gana_a_contiene(monkeypatch):
    _mock_historial(monkeypatch, ["cat, tomcat, cat", "tomcat"])
    res = tag_suggest.sugerir(query="cat")
    assert res[0]["tag"] == "cat"
    assert {"tag": "tomcat", "count": 2} in res


def test_query_corta_solo_prefijo(monkeypatch):
    _mock_historial(monkeypatch, ["ab, xab"])
    res = tag_suggest.sugerir(query="ab")
    assert [r["tag"] for r in res] == ["ab"]


def test_limit(monkeypatch):
    _mock_historial(monkeypatch, ["a, b, c, d, e"])
    assert len(tag_suggest.sugerir(limit=3)) == 3
