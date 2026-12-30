"""Montaje de video a partir de imágenes: Ken Burns + fundidos.

Convierte una secuencia de imágenes generadas en un clip vertical con paneo y
zoom lento, encadenadas con crossfade y de duración EXACTA. Es la pieza que
convierte "imágenes" en "metraje": vive en la Forja porque es trabajo visual,
y los consumidores (Shorts Forge, Mist) solo piden el clip.
"""

import subprocess
from pathlib import Path

OUT_W, OUT_H, FPS = 1080, 1920, 30
KEN_BURNS_ZOOM = 1.18          # zoom máximo del paneo: sutil, de documental
MIN_CLIP_SECONDS = 0.5


def _motion(index: int, frames: int) -> tuple[str, str]:
    """Expresiones x/y del zoompan, alternadas por índice para no panear igual."""
    span_x, span_y = "(iw-iw/zoom)", "(ih-ih/zoom)"
    return {
        0: (f"{span_x}/2", f"{span_y}/2"),                      # zoom centrado
        1: (f"{span_x}*on/{frames}", f"{span_y}/2"),            # paneo a la derecha
        2: (f"{span_x}/2", f"{span_y}*on/{frames}"),            # paneo hacia abajo
        3: (f"{span_x}*(1-on/{frames})", f"{span_y}/2"),        # paneo a la izquierda
    }[index % 4]


def build_kenburns_video(images: list[Path | str], duration: float, out_path: Path | str,
                         crossfade: float = 0.6, dim: float = 0.15,
                         encoder: str = 'h264_nvenc',
                         width: int = OUT_W, height: int = OUT_H) -> Path:
    """Encadena las imágenes en un MP4 de EXACTAMENTE ``duration`` segundos.

    Cada imagen entra como un único frame (``-framerate 1 -t 1``) y ``zoompan``
    la expande a los frames que le tocan: así la duración no depende de cuántos
    frames traiga el input. Con ``crossfade`` los segmentos se solapan, por lo
    que se alargan para que el total siga siendo el pedido. ``dim`` oscurece el
    resultado (0-0.6) para que un texto superpuesto se lea.
    """
    imgs = [Path(p) for p in images]
    if not imgs:
        raise ValueError('build_kenburns_video necesita al menos una imagen')
    duration = max(float(duration), MIN_CLIP_SECONDS)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    n = len(imgs)
    fade = max(0.0, float(crossfade))
    per_image = (duration + (n - 1) * fade) / n if n > 1 else duration
    # El fundido no puede comerse la mitad del segmento: si no, cada imagen
    # pasa más tiempo en transición que a la vista.
    if n > 1 and fade >= per_image / 2:
        fade = 0.0
        per_image = duration / n
    frames = max(1, int(round(per_image * FPS)))
    # Upscale intermedio: el zoompan trabaja con subpíxeles y no tiembla.
    mid_w, mid_h = width * 3 // 2, height * 3 // 2

    inputs: list[str] = []
    filters: list[str] = []
    for i, img in enumerate(imgs):
        inputs += ['-loop', '1', '-framerate', '1', '-t', '1', '-i', str(img)]
        x_expr, y_expr = _motion(i, frames)
        filters.append(
            f"[{i}:v]scale={mid_w}:{mid_h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={mid_w}:{mid_h},setsar=1,"
            f"zoompan=z='1+{KEN_BURNS_ZOOM - 1:.3f}*on/{frames}'"
            f":x='{x_expr}':y='{y_expr}':d={frames}:s={width}x{height}:fps={FPS},"
            f"settb=AVTB[v{i}]"
        )

    dim = min(0.6, max(0.0, float(dim)))
    dim_filter = f",eq=brightness=-{dim:.3f}" if dim > 0 else ''

    if n > 1 and fade > 0:
        prev = '[v0]'
        for i in range(1, n):
            offset = i * (per_image - fade)
            label = '[v]' if i == n - 1 else f'[x{i}]'
            filters.append(
                f"{prev}[v{i}]xfade=transition=fade:duration={fade:.3f}"
                f":offset={offset:.3f}{label}"
            )
            prev = label
        filters.append(f"[v]format=yuv420p{dim_filter}[vout]")
    else:
        concat_in = ''.join(f'[v{i}]' for i in range(n))
        filters.append(f"{concat_in}concat=n={n}:v=1:a=0,format=yuv420p{dim_filter}[vout]")

    enc = (['-c:v', 'h264_nvenc', '-preset', 'p5', '-cq', '23']
           if encoder == 'h264_nvenc'
           else ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20'])

    cmd = ['ffmpeg', '-y', *inputs,
           '-filter_complex', ';'.join(filters),
           '-map', '[vout]', '-an',
           '-t', f'{duration:.3f}',
           *enc, '-movflags', '+faststart', str(out_path)]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError as exc:
        # ffmpeg no está en el PATH: sin esto se propagaba un FileNotFoundError
        # crudo (→ 500 opaco). Mensaje accionable: el montaje necesita ffmpeg.
        raise RuntimeError(
            'ffmpeg no está instalado o no está en el PATH; es necesario para '
            'montar el video de la secuencia.'
        ) from exc
    if p.returncode != 0:
        raise RuntimeError('FFmpeg Ken Burns falló:\n' + p.stderr[-1800:])
    return out_path
