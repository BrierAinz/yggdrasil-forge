"""Test del parseo de frames binarios de preview."""

import base64

import pytest

from app.services.progress import ComfyUIProgressClient


def _frame(event_type: int, fmt: int, payload: bytes) -> bytes:
    return event_type.to_bytes(4, "big") + fmt.to_bytes(4, "big") + payload


@pytest.mark.anyio
async def test_preview_binario_se_convierte_en_evento(monkeypatch):
    frames = [
        _frame(1, 1, b"jpegbytes"),
        '{"type": "executed", "data": {"prompt_id": "p1", "node": null}}',
    ]

    class FakeWS:
        def __aiter__(self):
            return self._gen()

        async def _gen(self):
            for f in frames:
                yield f

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    def fake_connect(url):
        return FakeWS()

    import app.services.progress as progress_mod
    monkeypatch.setattr(progress_mod.websockets, "connect", fake_connect)

    client = ComfyUIProgressClient(base_url="http://x:1")
    eventos = [ev async for ev in client.stream_progress("p1")]
    assert eventos[0]["type"] == "preview"
    assert eventos[0]["value"].startswith("data:image/jpeg;base64,")
    assert base64.b64decode(eventos[0]["value"].split(",", 1)[1]) == b"jpegbytes"
    assert eventos[-1]["type"] == "executed"
