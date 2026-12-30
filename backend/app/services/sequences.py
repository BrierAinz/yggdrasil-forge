"""Orquestación de secuencias visuales: prompts -> imágenes -> clip montado.

Une las tres piezas de la especialidad visual de la Forja:
``scene_prompts`` (cómo se le habla al modelo), la generación de imágenes y
``video_engine`` (cómo se convierten en metraje). Los consumidores piden una
escena y una duración; todo lo de arriba es problema de la Forja.

Caché: con ``cache_key`` las imágenes se guardan en
``data/sequences/{cache_key}/{huella de la escena}/NN.png``. La huella incluye
escena y beats, así que cambiar la historia regenera y repetirla no gasta GPU.
"""

import asyncio
import hashlib
import json
import math
import os
import re
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from app.services import gallery, scene_prompts, video_engine

BASE_DIR = Path(__file__).resolve().parents[3]
SEQUENCES_DIR = BASE_DIR / 'data' / 'sequences'
VIDEOS_DIR = BASE_DIR / 'data' / 'sequence_videos'


def _safe(nombre: str) -> str:
    """Nombre utilizable como carpeta/archivo (y sin escaparse del directorio)."""
    limpio = re.sub(r'[^A-Za-z0-9_\-]', '_', str(nombre or ''))
    return limpio[:64] or 'seq'


def _scene_fingerprint(scene: str, beats: list[str], *,
                       loras: list[dict[str, Any]] | None = None,
                       negative_extra: str = '',
                       model: str | None = None,
                       steps: int | None = None) -> str:
    """Huella de todo lo que cambia las IMÁGENES de la secuencia.

    Si algo altera lo que se genera y no entra acá, la caché sirve las
    imágenes viejas y parece que el cambio no hizo nada. Ya pasaba al
    cambiar de modelo: el ``force`` existe justo para tapar eso a mano.
    Con ``model`` y ``steps`` dentro, cambiarlos invalida la caché solo,
    que es lo que uno espera; ``force`` queda para regenerar a propósito
    con los MISMOS parámetros (otra seed, o un modelo actualizado en disco
    bajo el mismo nombre).

    No entran los parámetros de MONTAJE (duración, crossfade, dim, tamaño
    de salida): esos no tocan las imágenes, solo el armado del clip, y
    meterlos regeneraría la GPU al cambiar un fundido.
    """
    raw = json.dumps(
        [scene.strip(), [b.strip() for b in beats], loras, negative_extra,
         model, steps],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:10]


def _encoder() -> str:
    return os.environ.get('FORJA_VIDEO_ENCODER', 'h264_nvenc')


class SequenceAborted(RuntimeError):
    """El cliente se fue: se corta la secuencia en vez de seguir gastando GPU."""


async def build_sequence(engine: Any, *, scene: str, beats: list[str], duration_s: float,
                         seconds_per_image: float = 5.0, crossfade_s: float = 0.6,
                         dim: float = 0.15, width: int = 768, height: int = 1344,
                         out_width: int = 1080, out_height: int = 1920,
                         steps: int = 22, model: str | None = None,
                         seed: int | None = None, cache_key: str | None = None,
                         timeout: float = 600.0, force: bool = False,
                         loras: list[dict[str, Any]] | None = None,
                         negative_extra: str = '',
                         is_aborted: Callable[[], Awaitable[bool]] | None = None,
                         ) -> dict[str, Any]:
    """Genera (o reusa) las imágenes de la escena y devuelve el clip montado.

    ``is_aborted`` es un callable async opcional que se consulta entre imágenes:
    si devuelve True se corta. Una secuencia son varios minutos de GPU y el
    cliente puede haberse ido hace rato (HTTP no lo avisa solo).
    """
    n_images = max(1, math.ceil(duration_s / seconds_per_image))
    prompts = scene_prompts.build_prompts(scene, beats, n_images)

    huella = _scene_fingerprint(
        scene, beats, loras=loras, negative_extra=negative_extra,
        model=model, steps=steps,
    )
    clave = _safe(cache_key) if cache_key else huella
    dest_dir = SEQUENCES_DIR / clave / huella
    dest_dir.mkdir(parents=True, exist_ok=True)
    if force:
        # Regenerar de verdad: al iterar prompts o modelos, la caché servía las
        # imágenes viejas y parecía que los cambios no hacían nada.
        for png in dest_dir.glob('*.png'):
            png.unlink()

    rutas: list[Path | str] = []
    nombres: list[str] = []
    reusadas = 0
    for i, prompt in enumerate(prompts):
        destino = dest_dir / f'{i:02d}.png'
        if destino.exists():
            reusadas += 1
            rutas.append(destino)
            nombres.append(destino.name)
            continue
        if is_aborted is not None and await is_aborted():
            raise SequenceAborted(
                f'cliente desconectado tras {i} de {n_images} imágenes')
        # Secuencial a propósito: ComfyUI serializa la cola igual.
        negative_prompt = scene_prompts.NEGATIVE_PROMPT
        if negative_extra:
            negative_prompt = f'{negative_prompt}, {negative_extra}'
        result = await engine.generate_sync(
            prompt=prompt,
            negative_prompt=negative_prompt,
            model=model,
            loras=loras,
            width=width,
            height=height,
            steps=steps,
            seed=None if seed is None else seed + i,
            timeout=timeout,
        )
        if not result.get('images'):
            raise RuntimeError(f'la generación de la imagen {i} no devolvió archivos')
        origen = gallery.resolve_image(result['images'][0])
        if origen is None or not Path(origen).is_file():
            raise RuntimeError(f'no se encontró en la galería: {result["images"][0]}')
        shutil.copy2(origen, destino)
        rutas.append(destino)
        nombres.append(destino.name)

    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    video = VIDEOS_DIR / f'{clave}_{huella}.mp4'
    # ffmpeg tarda decenas de segundos y es bloqueante: fuera del event loop,
    # o la API entera deja de responder mientras monta el clip.
    await asyncio.to_thread(
        video_engine.build_kenburns_video,
        rutas, duration_s, video,
        crossfade=crossfade_s, dim=dim, encoder=_encoder(),
        width=out_width, height=out_height,
    )

    return {
        'video': video.name,
        'video_url': f'/api/v1/videos/{video.name}',
        'images': nombres,
        'image_urls': [f'/api/v1/videos/frames/{clave}/{huella}/{n}' for n in nombres],
        'n_images': len(rutas),
        'reused': reusadas,
    }


def resolve_video(filename: str) -> Path | None:
    """Resuelve un video de secuencia dentro de VIDEOS_DIR (bloquea traversal)."""
    if not filename or filename in {'', '.', '..'}:
        return None
    # NUL byte: ``Path.resolve()`` lanza ``ValueError: embedded null character
    # in path`` y el endpoint respondía 500 con traceback. Mismo caso que ya se
    # arregló en ``gallery.resolve_image`` (e19a669); acá faltaba porque
    # ``resolve_frame`` sí filtra por regex y este camino no.
    if '\x00' in filename:
        return None
    candidato = (VIDEOS_DIR / filename).resolve()
    try:
        candidato.relative_to(VIDEOS_DIR.resolve())
    except ValueError:
        return None
    return candidato if candidato.is_file() else None


_FRAME_RE = re.compile(r'^[A-Za-z0-9_\-]{1,40}\.png$')


def resolve_frame(clave: str, huella: str, filename: str) -> Path | None:
    """Resuelve un frame cacheado de una secuencia (bloquea traversal)."""
    if not all((clave, huella, filename)) or not _FRAME_RE.match(filename):
        return None
    candidato = (SEQUENCES_DIR / _safe(clave) / _safe(huella) / filename).resolve()
    try:
        candidato.relative_to(SEQUENCES_DIR.resolve())
    except ValueError:
        return None
    return candidato if candidato.is_file() else None
