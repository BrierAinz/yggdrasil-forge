"""Tests del montaje Ken Burns con ffmpeg (subprocess mockeado: no necesita GPU ni ffmpeg real)."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services import video_engine


def _ok():
    return SimpleNamespace(returncode=0, stderr='')


def _fail():
    return SimpleNamespace(returncode=1, stderr='x' * 5000)


def _run_build(tmp_path, n=2, **kwargs):
    imgs = [tmp_path / f'img{i}.png' for i in range(n)]
    out = tmp_path / 'out.mp4'
    with patch.object(video_engine.subprocess, 'run', return_value=_ok()) as run:
        video_engine.build_kenburns_video(imgs, kwargs.pop('duration', 10.0), out, **kwargs)
    assert run.call_count == 1
    cmd = run.call_args[0][0]
    return cmd, cmd[cmd.index('-filter_complex') + 1]


class TestValidacion:
    def test_sin_imagenes_rechaza(self, tmp_path):
        with pytest.raises(ValueError, match='al menos una imagen'):
            video_engine.build_kenburns_video([], 10.0, tmp_path / 'out.mp4')

    def test_ffmpeg_falla_lanza_runtime_error(self, tmp_path):
        with patch.object(video_engine.subprocess, 'run', return_value=_fail()):
            with pytest.raises(RuntimeError, match='FFmpeg Ken Burns falló'):
                video_engine.build_kenburns_video(
                    [tmp_path / 'a.png'], 10.0, tmp_path / 'out.mp4'
                )

    def test_crea_directorio_padre(self, tmp_path):
        out = tmp_path / 'anidado' / 'profundo' / 'out.mp4'
        with patch.object(video_engine.subprocess, 'run', return_value=_ok()):
            video_engine.build_kenburns_video([tmp_path / 'a.png'], 10.0, out)
        assert out.parent.is_dir()


class TestCadenaDeFiltros:
    def test_una_imagen_usa_concat_no_xfade(self, tmp_path):
        _, filtros = _run_build(tmp_path, n=1)
        assert 'concat=n=1' in filtros
        assert 'xfade' not in filtros

    def test_varias_imagenes_usan_xfade(self, tmp_path):
        _, filtros = _run_build(tmp_path, n=3)
        assert filtros.count('xfade=transition=fade') == 2
        assert 'concat' not in filtros

    def test_crossfade_excesivo_desactiva_fundido(self, tmp_path):
        # fade >= per_image/2: cada imagen pasaría más tiempo en transición que a la vista.
        _, filtros = _run_build(tmp_path, n=2, duration=10.0, crossfade=9.0)
        assert 'xfade' not in filtros
        assert 'concat=n=2' in filtros

    def test_crossfade_cero_usa_concat(self, tmp_path):
        _, filtros = _run_build(tmp_path, n=2, crossfade=0.0)
        assert 'concat=n=2' in filtros
        assert 'xfade' not in filtros

    def test_offsets_de_crossfade_conservan_duracion_total(self, tmp_path):
        cmd, filtros = _run_build(tmp_path, n=3, duration=10.0, crossfade=1.0)

        assert 'duration=1.000:offset=3.000' in filtros
        assert 'duration=1.000:offset=6.000' in filtros
        assert cmd[cmd.index('-t', cmd.index('-map')) + 1] == '10.000'

    def test_crossfade_negativo_se_clampa_a_cero(self, tmp_path):
        _, filtros = _run_build(tmp_path, n=2, crossfade=-2.0)
        assert 'xfade' not in filtros
        assert 'concat=n=2' in filtros

    def test_duracion_menor_al_minimo_se_clampa(self, tmp_path):
        cmd, filtros = _run_build(tmp_path, n=1, duration=0.01)

        assert cmd[cmd.index('-t', cmd.index('-map')) + 1] == '0.500'
        assert ':d=15:' in filtros  # 0.5 s * 30 fps

    def test_duracion_corta_con_varias_imagenes_mantiene_al_menos_un_frame(self, tmp_path):
        _, filtros = _run_build(tmp_path, n=100, duration=0.01, crossfade=0.0)
        assert filtros.count(':d=1:') == 100

    def test_dim_aplica_filtro_eq(self, tmp_path):
        _, filtros = _run_build(tmp_path, n=1, dim=0.2)
        assert 'eq=brightness=-0.200' in filtros

    def test_dim_cero_no_aplica_eq(self, tmp_path):
        _, filtros = _run_build(tmp_path, n=1, dim=0.0)
        assert 'eq=' not in filtros

    def test_dim_se_clampa_a_0_6(self, tmp_path):
        _, filtros = _run_build(tmp_path, n=1, dim=1.5)
        assert 'eq=brightness=-0.600' in filtros

    def test_cada_imagen_es_un_frame_unico(self, tmp_path):
        cmd, filtros = _run_build(tmp_path, n=2)
        # -framerate 1 -t 1 por input: la duración no depende de los frames del origen.
        assert cmd.count('-framerate') == 2
        assert cmd.count('-loop') == 2
        assert filtros.count('zoompan=') == 2

    def test_zoompan_alterna_movimiento_y_respeta_dimensiones(self, tmp_path):
        _, filtros = _run_build(tmp_path, n=4, width=720, height=1280)

        assert filtros.count('scale=1080:1920') == 4
        assert filtros.count(':s=720x1280:fps=30') == 4
        assert "x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2'" in filtros
        assert "x='(iw-iw/zoom)*on/" in filtros
        assert "y='(ih-ih/zoom)*on/" in filtros
        assert "x='(iw-iw/zoom)*(1-on/" in filtros

    def test_subprocess_se_invoca_sin_shell_y_captura_error(self, tmp_path):
        imgs = [tmp_path / 'a.png']
        out = tmp_path / 'out.mp4'
        with patch.object(video_engine.subprocess, 'run', return_value=_ok()) as run:
            video_engine.build_kenburns_video(imgs, 5.0, out)

        run.assert_called_once()
        assert run.call_args.kwargs == {'capture_output': True, 'text': True}
        assert run.call_args.args[0][0] == 'ffmpeg'


class TestEncoder:
    def test_nvenc_por_defecto(self, tmp_path):
        cmd, _ = _run_build(tmp_path, n=1)
        assert 'h264_nvenc' in cmd
        assert '-cq' in cmd

    def test_libx264_alternativo(self, tmp_path):
        cmd, _ = _run_build(tmp_path, n=1, encoder='libx264')
        assert 'libx264' in cmd
        assert '-crf' in cmd

    def test_duracion_exacta_en_comando(self, tmp_path):
        cmd, _ = _run_build(tmp_path, n=2, duration=12.5)
        idx = cmd.index('-t', cmd.index('-map'))
        assert cmd[idx + 1] == '12.500'

    def test_movflags_faststart(self, tmp_path):
        cmd, _ = _run_build(tmp_path, n=1)
        assert '+faststart' in cmd

    def test_devuelve_el_path_de_salida(self, tmp_path):
        out = tmp_path / 'out.mp4'
        with patch.object(video_engine.subprocess, 'run', return_value=_ok()):
            result = video_engine.build_kenburns_video([tmp_path / 'a.png'], 5.0, out)
        assert result == Path(out)
