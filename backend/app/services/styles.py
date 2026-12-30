"""Gestor de la biblioteca de estilos de prompt."""

import re
from pathlib import Path
from typing import Any

from app.persistence.collections import load_collection, ordinal_key, save_collection

DATA_DIR = Path(__file__).resolve().parents[3] / "data"
STYLES_FILE = DATA_DIR / "styles.json"


BUILTIN_STYLES: list[dict[str, Any]] = [
    {
        "id": "cinematic",
        "name": "Cinematic",
        "positive_suffix": "cinematic film still, dramatic lighting, shallow depth of field, film grain, color graded",
        "negative": "cartoon, anime, illustration, low quality",
        "description": "Look cinematográfico con iluminación dramática y grano de película.",
        "builtin": True,
    },
    {
        "id": "photoreal",
        "name": "Photorealistic",
        "positive_suffix": "RAW photo, photorealistic, 8k uhd, natural lighting, high detail skin texture",
        "negative": "painting, drawing, cgi, render, blurry",
        "description": "Fotografía realista de alta fidelidad y textura natural.",
        "builtin": True,
    },
    {
        "id": "anime",
        "name": "Anime",
        "positive_suffix": "anime style, vibrant colors, clean lineart, detailed background, studio quality",
        "negative": "photorealistic, 3d render, low quality, deformed",
        "description": "Estilo anime con colores vibrantes y líneas limpias.",
        "builtin": True,
    },
    {
        "id": "pixel-art",
        "name": "Pixel Art",
        "positive_suffix": "pixel art, 16-bit, limited palette, crisp pixels, game asset",
        "negative": "blurry, antialiased, photorealistic",
        "description": "Arte pixelado con paleta limitada y píxeles nítidos.",
        "builtin": True,
    },
    {
        "id": "fantasy",
        "name": "Fantasy",
        "positive_suffix": "epic fantasy digital art, intricate details, dramatic atmosphere, concept art quality",
        "negative": "photo, modern, low detail",
        "description": "Arte digital de fantasía épica con atmósfera dramática.",
        "builtin": True,
    },
    {
        "id": "cyberpunk",
        "name": "Cyberpunk",
        "positive_suffix": "cyberpunk, neon lights, rain, high contrast, futuristic cityscape, blade runner style",
        "negative": "daylight, rural, medieval",
        "description": "Estética cyberpunk con luces de neón y ciudad futurista.",
        "builtin": True,
    },
    {
        "id": "product",
        "name": "Product",
        "positive_suffix": "product photography, studio lighting, white background, sharp focus, commercial quality",
        "negative": "cluttered background, shadows, low quality",
        "description": "Fotografía de producto con fondo blanco y luz de estudio.",
        "builtin": True,
    },
    {
        "id": "sketch-color",
        "name": "Colored Sketch",
        "positive_suffix": "colored illustration from sketch, clean colors, professional coloring",
        "negative": "monochrome, unfinished",
        "description": "Ilustración coloreada a partir de boceto, con colores limpios.",
        "builtin": True,
    },
]


def _generate_id(name: str) -> str:
    """Genera un id kebab-case a partir del nombre."""
    base = re.sub(r"[^\w\s-]", "", name).strip().lower()
    base = re.sub(r"[-\s]+", "-", base)
    return base[:32]


def _load_styles() -> list[dict[str, Any]]:
    """Carga los estilos desde disco. Re-seedea si el JSON está corrupto."""
    return load_collection(
        STYLES_FILE,
        'styles',
        default=BUILTIN_STYLES,
        key=ordinal_key,
        rewrite_invalid=True,
        write_default_if_absent=True,
    )


def _save_styles(styles: list[dict[str, Any]]) -> None:
    """Persiste la lista de estilos en JSON."""
    save_collection(
        STYLES_FILE,
        'styles',
        styles,
        key=ordinal_key,
    )


def list_styles() -> list[dict[str, Any]]:
    """Devuelve todos los estilos de la biblioteca."""
    return _load_styles()


def save_style(
    name: str,
    positive_suffix: str,
    negative: str = "",
    description: str = "",
) -> dict[str, Any]:
    """Crea un estilo personalizado y lo persiste."""
    styles = _load_styles()
    style_id = _generate_id(name)

    if not style_id:
        raise ValueError(
            f"cannot generate style id from name '{name}' "
            "(needs at least one alphanumeric, underscore, hyphen or space)"
        )

    if any(s["id"] == style_id or s["name"].lower() == name.lower() for s in styles):
        raise ValueError(f"Style '{name}' already exists")

    new_style = {
        "id": style_id,
        "name": name.strip(),
        "positive_suffix": positive_suffix.strip(),
        "negative": negative.strip(),
        "description": description.strip(),
        "builtin": False,
    }
    styles.append(new_style)
    _save_styles(styles)
    return new_style


def delete_style(style_id: str) -> bool:
    """Elimina un estilo si no es builtin. Devuelve True si se eliminó."""
    styles = _load_styles()
    for idx, style in enumerate(styles):
        if style["id"] == style_id:
            if style.get("builtin", False):
                return False
            styles.pop(idx)
            _save_styles(styles)
            return True
    return False
