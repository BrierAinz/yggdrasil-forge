"""Sugerencias de tags a partir de los prompts del historial propio."""

from __future__ import annotations

from collections import Counter

from app.services import history


def _tokenizar(prompt: str) -> list[str]:
    return [t.strip().lower() for t in prompt.split(",") if t.strip()]


def sugerir(query: str = "", limit: int = 12) -> list[dict[str, str | int]]:
    """Tags más frecuentes del historial que empiezan por (o contienen) query."""
    contador: Counter[str] = Counter()
    for entry in history.list_entries(limit=500):
        params = entry.get("params", {})
        for campo in ("prompt", "negative_prompt"):
            texto = params.get(campo) or ""
            contador.update(_tokenizar(texto))

    q = query.strip().lower()
    if q:
        candidatos = [
            (tag, n) for tag, n in contador.items()
            if tag.startswith(q) or (len(q) >= 3 and q in tag)
        ]
        # prefijo primero, luego frecuencia
        candidatos.sort(key=lambda x: (not x[0].startswith(q), -x[1], x[0]))
    else:
        candidatos = contador.most_common()

    return [{"tag": tag, "count": n} for tag, n in candidatos[:limit]]
