"""Regresión: ffmpeg ausente del PATH debe dar un error accionable.

`build_kenburns_video` llamaba `subprocess.run(['ffmpeg', ...])` sin capturar
`FileNotFoundError`. Si ffmpeg no está instalado/en el PATH, se propagaba un
FileNotFoundError crudo (→ 500 opaco en la API de secuencias). Ahora se traduce
a un RuntimeError con mensaje que dice qué falta.
"""

from __future__ import annotations

import pytest
from PIL import Image

from app.services import video_engine


def _imgs(tmp_path, n=2):
    out = []
    for i in range(n):
        p = tmp_path / f"frame_{i}.png"
        Image.new("RGB", (16, 16), "blue").save(p)
        out.append(p)
    return out


def test_ffmpeg_ausente_da_runtimeerror_accionable(monkeypatch, tmp_path):
    def _boom(*args, **kwargs):
        raise FileNotFoundError("[Errno 2] No such file or directory: 'ffmpeg'")

    monkeypatch.setattr(video_engine.subprocess, "run", _boom)

    with pytest.raises(RuntimeError, match="ffmpeg"):
        video_engine.build_kenburns_video(
            _imgs(tmp_path), duration=2.0, out_path=tmp_path / "out.mp4"
        )
