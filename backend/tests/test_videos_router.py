"""Tests del router que sirve clips y frames de secuencias."""

import pytest
from fastapi.testclient import TestClient

from app.services import sequences


@pytest.fixture
def seq_dirs(monkeypatch, tmp_path):
    seqs = tmp_path / 'sequences'
    vids = tmp_path / 'videos'
    monkeypatch.setattr(sequences, 'SEQUENCES_DIR', seqs)
    monkeypatch.setattr(sequences, 'VIDEOS_DIR', vids)
    return seqs, vids


class TestGetVideo:
    def test_200_con_mp4(self, client: TestClient, seq_dirs):
        _, vids = seq_dirs
        vids.mkdir(parents=True)
        (vids / 'clip.mp4').write_bytes(b'\x00\x00\x00\x20ftypmp42')
        response = client.get('/api/v1/videos/clip.mp4')
        assert response.status_code == 200
        assert response.headers['content-type'] == 'video/mp4'
        assert response.content.startswith(b'\x00\x00\x00\x20ftyp')

    def test_404_inexistente(self, client: TestClient, seq_dirs):
        response = client.get('/api/v1/videos/no-esta.mp4')
        assert response.status_code == 404
        assert 'no existe el video' in response.json()['detail']

    def test_404_traversal(self, client: TestClient, seq_dirs):
        # TestClient normaliza '../', pero el guardián también rechaza nombres vacíos/raros.
        response = client.get('/api/v1/videos/..%2F..%2FSTATUS.md')
        assert response.status_code == 404


class TestGetFrame:
    def test_200_con_png(self, client: TestClient, seq_dirs):
        seqs, _ = seq_dirs
        d = seqs / 'clave' / 'huella'
        d.mkdir(parents=True)
        # PNG mínimo válido de 1x1.
        png = bytes.fromhex(
            '89504e470d0a1a0a0000000d494844520000000100000001080600000'
            '01f15c4890000000d49444154789c626001000000ffff030000060005'
            '57bfabd40000000049454e44ae426082'
        )
        (d / '00.png').write_bytes(png)
        response = client.get('/api/v1/videos/frames/clave/huella/00.png')
        assert response.status_code == 200
        assert response.headers['content-type'] == 'image/png'

    def test_404_inexistente(self, client: TestClient, seq_dirs):
        response = client.get('/api/v1/videos/frames/clave/huella/99.png')
        assert response.status_code == 404
        assert 'frame no encontrado' in response.json()['detail']

    def test_404_extension_no_png(self, client: TestClient, seq_dirs):
        response = client.get('/api/v1/videos/frames/clave/huella/00.mp4')
        assert response.status_code == 404

    def test_404_nombre_invalido(self, client: TestClient, seq_dirs):
        response = client.get('/api/v1/videos/frames/clave/huella/..png')
        assert response.status_code == 404
