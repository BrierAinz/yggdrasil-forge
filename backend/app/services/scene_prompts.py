"""Prompting de escenas para SDXL: la Forja sabe cómo se le habla al modelo.

Los consumidores (Shorts Forge, Mist, agentes) mandan QUÉ quieren ver —la
escena y, si la tienen, los planos del guion— y la Forja pone el cómo: estilo,
negativos y variación de encuadres.

Reglas aprendidas generando de verdad (2026-07-19):
  - La escena tiene que ir EN INGLÉS y AL FRENTE. Con la descripción en
    español el modelo la ignora y el resto del prompt define la imagen: ocho
    imágenes de una "cafetería" salieron ocho pasillos.
  - Los encuadres genéricos describen la CÁMARA, nunca un lugar; si describen
    un lugar, pisan la identidad de la escena pedida.
  - "no people" en el negativo no alcanza: hace falta "deserted, nobody" en el
    positivo o se cuelan figuras humanas.
"""

STYLE_SUFFIX = (
    "deserted, nobody, liminal space, starfield aesthetic, "
    "eerie documentary photograph, volumetric fog, unsettling atmosphere, "
    "analog horror palette, film grain, photorealistic, 35mm"
)

NEGATIVE_PROMPT = (
    "people, person, face, hands, text, letters, watermark, logo, signature, "
    "cartoon, anime, lowres, blurry, jpeg artifacts, oversaturated, deformed, "
    "gore, blood, nsfw"
)

# Encuadres de cámara que se ciclan para que una secuencia no repita imagen.
SHOTS = (
    "wide establishing shot, deep perspective",
    "low angle shot looking up",
    "view framed through an open doorway",
    "close detail of a worn surface, shallow depth of field",
    "symmetrical centered composition, vanishing point",
    "high angle shot looking down",
    "reflection on a wet floor under fluorescent light",
    "far corner of the room in shadow",
)


def build_prompts(scene: str, beats: list[str] | None, n_images: int,
                  style: str = STYLE_SUFFIX) -> list[str]:
    """``n_images`` prompts de una misma escena, variando el plano.

    ``beats`` son los planos que el consumidor ya escribió (p. ej. los que el
    guionista de Shorts Forge redacta para el capítulo); si vienen, mandan
    ellos y se ciclan. Si no, se usan los encuadres genéricos de cámara.
    """
    if n_images < 1:
        raise ValueError('n_images debe ser >= 1')
    base = (scene or '').strip()
    if not base:
        raise ValueError('scene no puede estar vacía')

    limpios = [b.strip() for b in (beats or []) if b and b.strip()]
    planos = limpios or list(SHOTS)
    return [f"{base}, {planos[i % len(planos)]}, {style}" for i in range(n_images)]
