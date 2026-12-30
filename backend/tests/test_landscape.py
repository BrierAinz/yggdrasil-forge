import pytest
from app.adapters.providers.landscape import ENGINES, STEPS
from app.main import app
from app.application.landscape_queue import Conflict, Queue
from fastapi.testclient import TestClient


def test_recovery_and_cancel(tmp_path):
    path = tmp_path / "store"
    q = Queue(path)
    first = q.create("glacier", 42, 20)
    other = q.create("twilight", 8, 20)
    q.change(other, "cancel")
    q.step()
    q.step()
    q = Queue(path)
    q.recover()
    assert [(j["state"], j["spent"]) for j in q.list()] == [
        ("cancelled", 0),
        ("queued", 2),
    ]
    for _ in range(STEPS - 2):
        assert q.step()
    assert not q.step()
    assert q.list()[1]["spent"] == 20
    with pytest.raises(Conflict):
        q.change(first, "cancel")
    q.change(other, "resume")
    assert q.step()
    assert q.list()[0]["spent"] == 1


def test_stale_render_cannot_commit(tmp_path, monkeypatch):
    q = Queue(tmp_path / "db")
    key = q.create("glacier", 12, 20)
    original = ENGINES["glacier"].strip

    def interrupt(seed, step):
        q.change(key, "cancel")
        q.change(key, "resume")
        return original(seed, step)

    monkeypatch.setattr(ENGINES["glacier"], "strip", interrupt)
    q.step()
    assert q.list()[0]["spent"] == 0
    assert q.list()[0]["state"] == "queued"


def test_failed_adapter_can_retry(tmp_path, monkeypatch):
    q = Queue(tmp_path / "db")
    key = q.create("glacier", 2, 20)
    with monkeypatch.context() as patch:
        patch.setattr(ENGINES["glacier"], "strip", lambda *_: 1 / 0)
        q.step()
    assert q.list()[0]["error"] == "ZeroDivisionError"
    q.change(key, "resume")
    q.step()
    assert q.list()[0]["spent"] == 1


@pytest.mark.parametrize(
    "params",
    [
        {"engine": "missing"},
        {"budget": 19},
        {"budget": True},
        {"seed": -1},
        {"budget": 20.5},
        {"unknown": 1},
    ],
)
def test_reject_before_admission(client, params):
    assert client.post("/api/v1/landscapes", json=params).status_code == 422
    assert not client.get("/api/v1/landscapes").json()["jobs"]


def test_api(client):
    assert client.get("/api/v1/landscapes/unknown/image").status_code == 404
    key = client.post("/api/v1/landscapes", json={}).json()["id"]
    path = "/api/v1/landscapes/" + key
    assert client.post(path + "/cancel").status_code == 200
    assert client.post(path + "/cancel").status_code == 409
    assert client.get(path + "/image").status_code == 409
    assert client.post(path + "/resume").status_code == 200
    assert client.get("/api/v1/landscapes").json()["jobs"][0]["id"] == key


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("FORJA_CPU_DEMO", "1")
    with TestClient(app) as session:
        yield session
