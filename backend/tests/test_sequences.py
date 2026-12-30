"""Tests de la orquestación de secuencias visuales (engine, galería y ffmpeg mockeados)."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.services import sequences


@pytest.fixture
def seq_dirs(monkeypatch, tmp_path):
    """Redirige la caché de secuencias y videos al tmp del test."""
    seqs = tmp_path / 'sequences'
    vids = tmp_path / 'videos'
    monkeypatch.setattr(sequences, 'SEQUENCES_DIR', seqs)
    monkeypatch.setattr(sequences, 'VIDEOS_DIR', vids)
    return seqs, vids


@pytest.fixture
def mock_video(monkeypatch):
    """Evita ffmpeg real: el video "montado" es solo un archivo tocado."""
    def fake_build(imgs, duration, out_path, **kwargs):
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).touch()
        return Path(out_path)

    monkeypatch.setattr(sequences.video_engine, 'build_kenburns_video', fake_build)


def _mock_engine(monkeypatch, tmp_path, images=('gen.png',)):
    """Engine falso + una imagen real en la galería para que el copy2 funcione.

    Se apunta ``resolve_image`` a un PNG de verdad en tmp: parchear
    ``Path.is_file`` global rompería a los propios fixtures.
    """
    engine = AsyncMock()
    engine.generate_sync = AsyncMock(
        return_value={'prompt_id': 'pid', 'images': list(images), 'status': {}}
    )
    fuente = tmp_path / 'galeria.png'
    fuente.write_bytes(b'\x89PNG fake')
    monkeypatch.setattr(sequences.gallery, 'resolve_image',
                        lambda name: fuente if images else None)
    return engine


def _build(engine, **kwargs):
    """Corre la corrutina desde un test síncrono (el repo no usa pytest-asyncio)."""
    return asyncio.run(sequences.build_sequence(engine, **kwargs))


class TestSafe:
    def test_limpia_caracteres_peligrosos(self):
        # Separadores Y puntos se convierten en '_': ni '/' ni '..' sobreviven,
        # así que no hay forma de armar un traversal con la clave de caché.
        assert sequences._safe('../etc/passwd') == '___etc_passwd'
        assert '/' not in sequences._safe('../..\\x')
        assert '..' not in sequences._safe('../../x')
        assert sequences._safe('un lobo: rojo') == 'un_lobo__rojo'

    def test_trunca_a_64(self):
        assert len(sequences._safe('a' * 200)) == 64

    def test_vacio_es_seq(self):
        assert sequences._safe('') == 'seq'
        assert sequences._safe(None) == 'seq'


class TestFingerprint:
    def test_estable_y_corta(self):
        a = sequences._scene_fingerprint('escena', ['b1'])
        b = sequences._scene_fingerprint('escena', ['b1'])
        assert a == b and len(a) == 10

    def test_cambia_con_la_escena_o_los_beats(self):
        base = sequences._scene_fingerprint('escena', ['b1'])
        assert base != sequences._scene_fingerprint('otra', ['b1'])
        assert base != sequences._scene_fingerprint('escena', ['b2'])
        # El whitespace no cambia la huella (se strippea).
        assert base == sequences._scene_fingerprint(' escena ', [' b1 '])


class TestResolveVideo:
    def test_video_existente(self, seq_dirs):
        _, vids = seq_dirs
        vids.mkdir(parents=True)
        (vids / 'clip.mp4').touch()
        assert sequences.resolve_video('clip.mp4') == (vids / 'clip.mp4').resolve()

    def test_video_inexistente(self, seq_dirs):
        assert sequences.resolve_video('no-esta.mp4') is None

    def test_bloquea_traversal(self, seq_dirs):
        assert sequences.resolve_video('../../STATUS.md') is None
        assert sequences.resolve_video('..') is None
        assert sequences.resolve_video('') is None

    def test_nul_byte_devuelve_none_no_valueerror(self, seq_dirs):
        """Path.resolve() explota con NUL y el endpoint respondía 500.

        Mismo caso ya corregido en gallery.resolve_image (e19a669); acá
        faltaba porque resolve_frame filtra por regex y este camino no.
        """
        assert sequences.resolve_video('clip\x00.mp4') is None
        assert sequences.resolve_video('\x00') is None

    @pytest.mark.parametrize('nombre', ['.', '...', 'C:\\Windows\\win.ini', '/etc/passwd',
                                        '..\\..\\STATUS.md', 'sub/../../STATUS.md'])
    def test_rutas_hostiles_nunca_resuelven_fuera(self, seq_dirs, nombre):
        resuelto = sequences.resolve_video(nombre)
        assert resuelto is None or resuelto.is_relative_to(sequences.VIDEOS_DIR.resolve())


class TestResolveFrame:
    def test_frame_existente(self, seq_dirs):
        seqs, _ = seq_dirs
        d = seqs / 'clave' / 'huella'
        d.mkdir(parents=True)
        (d / '00.png').touch()
        assert sequences.resolve_frame('clave', 'huella', '00.png') == (d / '00.png').resolve()

    def test_rechaza_extension_no_png(self, seq_dirs):
        assert sequences.resolve_frame('clave', 'huella', '00.mp4') is None

    def test_rechaza_nombres_raros(self, seq_dirs):
        assert sequences.resolve_frame('clave', 'huella', '..png') is None
        assert sequences.resolve_frame('clave', 'huella', 'sub/dir.png') is None

    def test_bloquea_traversal_en_segmentos(self, seq_dirs):
        assert sequences.resolve_frame('..', '..', '00.png') is None

    def test_frame_inexistente(self, seq_dirs):
        assert sequences.resolve_frame('clave', 'huella', '00.png') is None


class TestBuildSequence:
    def test_genera_todas_las_imagenes(self, seq_dirs, mock_video, monkeypatch, tmp_path):
        engine = _mock_engine(monkeypatch, tmp_path)
        result = _build(engine, scene='empty cafeteria', beats=[], duration_s=10.0,
                        seconds_per_image=5.0, cache_key='test')

        assert result['n_images'] == 2
        assert result['reused'] == 0
        assert result['images'] == ['00.png', '01.png']
        assert result['video_url'] == f"/api/v1/videos/{result['video']}"
        assert engine.generate_sync.await_count == 2

    def test_cuenta_imagenes_por_duracion(self, seq_dirs, mock_video, monkeypatch, tmp_path):
        engine = _mock_engine(monkeypatch, tmp_path)
        result = _build(engine, scene='escena', beats=[], duration_s=11.0,
                        seconds_per_image=5.0, cache_key='test')
        assert result['n_images'] == 3  # ceil(11/5)

    def test_segunda_llamada_reusa_cache(self, seq_dirs, mock_video, monkeypatch, tmp_path):
        engine = _mock_engine(monkeypatch, tmp_path)
        kwargs = dict(scene='escena', beats=[], duration_s=10.0,
                      seconds_per_image=5.0, cache_key='test')

        _build(engine, **kwargs)
        engine.generate_sync.reset_mock()
        result = _build(engine, **kwargs)

        assert result['reused'] == 2
        assert engine.generate_sync.await_count == 0

    def test_historia_distinta_regenera(self, seq_dirs, mock_video, monkeypatch, tmp_path):
        """Bug real que esto previene: un guion nuevo reusando las imágenes del viejo."""
        engine = _mock_engine(monkeypatch, tmp_path)
        _build(engine, scene='escena A', beats=[], duration_s=5.0, cache_key='test')
        engine.generate_sync.reset_mock()
        result = _build(engine, scene='escena B', beats=[], duration_s=5.0, cache_key='test')

        assert result['reused'] == 0
        assert engine.generate_sync.await_count == 1

    def test_beats_distintos_tambien_regeneran(self, seq_dirs, mock_video, monkeypatch, tmp_path):
        engine = _mock_engine(monkeypatch, tmp_path)
        _build(engine, scene='escena', beats=['uno'], duration_s=5.0, cache_key='test')
        engine.generate_sync.reset_mock()
        result = _build(engine, scene='escena', beats=['dos'], duration_s=5.0, cache_key='test')

        assert result['reused'] == 0

    def test_force_regenera_misma_historia(self, seq_dirs, mock_video, monkeypatch, tmp_path):
        engine = _mock_engine(monkeypatch, tmp_path)
        kwargs = dict(scene='escena', beats=[], duration_s=5.0, cache_key='test')

        _build(engine, **kwargs)
        engine.generate_sync.reset_mock()
        result = _build(engine, force=True, **kwargs)

        assert result['reused'] == 0
        assert engine.generate_sync.await_count == 1

    def test_desconexion_aborta_antes_de_generar(self, seq_dirs, mock_video, monkeypatch, tmp_path):
        engine = _mock_engine(monkeypatch, tmp_path)
        is_aborted = AsyncMock(return_value=True)

        with pytest.raises(sequences.SequenceAborted, match='0 de 2 imágenes'):
            _build(engine, scene='escena', beats=[], duration_s=10.0,
                   seconds_per_image=5.0, cache_key='test', is_aborted=is_aborted)

        assert is_aborted.await_count == 1
        assert engine.generate_sync.await_count == 0

    def test_cache_completo_no_consulta_desconexion(self, seq_dirs, mock_video,
                                                    monkeypatch, tmp_path):
        engine = _mock_engine(monkeypatch, tmp_path)
        kwargs = dict(scene='escena', beats=[], duration_s=5.0, cache_key='test')
        _build(engine, **kwargs)
        engine.generate_sync.reset_mock()
        is_aborted = AsyncMock(return_value=True)

        result = _build(engine, is_aborted=is_aborted, **kwargs)

        assert result['reused'] == 1
        assert is_aborted.await_count == 0
        assert engine.generate_sync.await_count == 0

    def test_seed_se_incrementa_por_imagen(self, seq_dirs, mock_video, monkeypatch, tmp_path):
        engine = _mock_engine(monkeypatch, tmp_path)
        _build(engine, scene='escena', beats=[], duration_s=10.0,
               seconds_per_image=5.0, cache_key='test', seed=100)

        seeds = [c.kwargs['seed'] for c in engine.generate_sync.await_args_list]
        assert seeds == [100, 101]

    def test_seed_none_se_respeta(self, seq_dirs, mock_video, monkeypatch, tmp_path):
        engine = _mock_engine(monkeypatch, tmp_path)
        _build(engine, scene='escena', beats=[], duration_s=5.0, cache_key='test')
        assert engine.generate_sync.await_args_list[0].kwargs['seed'] is None

    def test_prompt_negativo_de_la_especialidad(self, seq_dirs, mock_video, monkeypatch, tmp_path):
        engine = _mock_engine(monkeypatch, tmp_path)
        _build(engine, scene='escena', beats=[], duration_s=5.0, cache_key='test')

        call = engine.generate_sync.await_args_list[0].kwargs
        assert call['negative_prompt'] == sequences.scene_prompts.NEGATIVE_PROMPT
        assert call['prompt'].startswith('escena, ')

    def test_sin_imagenes_en_respuesta_falla(self, seq_dirs, mock_video, monkeypatch, tmp_path):
        engine = _mock_engine(monkeypatch, tmp_path, images=[])
        with pytest.raises(RuntimeError, match='no devolvió archivos'):
            _build(engine, scene='escena', beats=[], duration_s=5.0, cache_key='test')

    def test_imagen_fuera_de_galeria_falla(self, seq_dirs, mock_video, monkeypatch):
        engine = AsyncMock()
        engine.generate_sync = AsyncMock(return_value={'images': ['x.png']})
        monkeypatch.setattr(sequences.gallery, 'resolve_image', lambda name: None)
        with pytest.raises(RuntimeError, match='no se encontró en la galería'):
            _build(engine, scene='escena', beats=[], duration_s=5.0, cache_key='test')

    def test_urls_de_frames_apuntan_al_router(self, seq_dirs, mock_video, monkeypatch, tmp_path):
        engine = _mock_engine(monkeypatch, tmp_path)
        result = _build(engine, scene='escena', beats=[], duration_s=5.0,
                        cache_key='mi clave!')

        # La clave se sanea antes de entrar en la URL.
        assert result['image_urls'][0].startswith('/api/v1/videos/frames/mi_clave_/')
        assert result['image_urls'][0].endswith('/00.png')
