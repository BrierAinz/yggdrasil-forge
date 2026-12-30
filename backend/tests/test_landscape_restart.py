"""Exercise an actual process loss and validate the downloaded pixels."""

import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]


def until(read, condition, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = read()
            if condition(result):
                return result
        except URLError:
            pass
        time.sleep(0.05)
    raise AssertionError("Worker did not reach the expected state")


@contextmanager
def server(database):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    local = build_opener(ProxyHandler({}))

    def request(path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = Request(
            f"http://127.0.0.1:{port}/api/v1" + path,
            data,
            {"X-Forge": "1", "Content-Type": "application/json"},
        )
        with local.open(req, timeout=3) as response:
            return response.read()

    started = time.monotonic()
    process = subprocess.Popen(
        [
            sys.executable,
            "-B",
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--no-access-log",
            "--port",
            str(port),
        ],
        cwd=ROOT,
        env={
            **os.environ,
            "FORJA_DB_PATH": str(database),
            "FORJA_CPU_DEMO": "1",
            "FORJA_WORKSPACES_DIR": str(database.parent / "work"),
            "FORJA_ARTIFACTS_DIR": str(database.parent / "artifacts"),
        },
    )
    try:
        until(lambda: request("/landscapes"), lambda data: b"engines" in data)
        assert process.poll() is None
        print(f"API ready in {time.monotonic() - started:.3f}s")
        yield request
    finally:
        process.kill()
        process.wait(timeout=10)


def test_restart_after_forced_stop(tmp_path):
    db = tmp_path / "image queue.sqlite"
    with server(db) as call:
        job = json.loads(call("/landscapes", {}))["id"]
        route = "/landscapes/" + job

        def status():
            return json.loads(call("/landscapes"))["jobs"][0]

        until(status, lambda row: row["spent"] >= 1)
        call(route + "/cancel", {})
        cancelled = status()
        assert cancelled["state"] == "cancelled"
        assert call(route + "/image?preview=true").startswith(b"\x89PNG")
        call(route + "/resume", {})
        saved = until(status, lambda row: row["spent"] > cancelled["spent"])
        assert saved["state"] == "running"
        print("cancelled at", cancelled["spent"], "interrupted at", saved["spent"])
    with server(db) as call:
        restored = status()
        assert restored["id"] == job and saved["spent"] <= restored["spent"] < 20
        done = until(status, lambda row: row["state"] == "done")
        assert done["spent"] == 20
        data = call(route + "/image")
        from io import BytesIO

        from PIL import Image, ImageChops

        with (
            Image.open(BytesIO(data)) as actual,
            Image.open(ROOT.parent / "examples/twilight.png") as expected,
        ):
            assert ImageChops.difference(actual, expected).getbbox() is None
        print(
            "restored at",
            restored["spent"],
            "finished at",
            done["spent"],
            "pixels match",
        )
