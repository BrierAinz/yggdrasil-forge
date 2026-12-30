"""Install and run the local React dashboard and FastAPI worker."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.request import build_opener, ProxyHandler
from urllib.error import URLError

ROOT = Path(__file__).resolve().parent
API = ROOT / "backend"
UI = ROOT / "frontend"
NPM = shutil.which("npm.cmd" if os.name == "nt" else "npm")
UV = shutil.which("uv")


def run(args, folder):
    subprocess.run(args, cwd=folder, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["install", "demo", "test"])
    args = parser.parse_args()
    if not NPM or not UV:
        parser.error("Install Node.js with npm and uv first")
    if args.command == "install":
        run([UV, "sync", "--locked", "--extra", "dev", "--python", sys.executable], API)
        run([NPM, "ci", "--ignore-scripts", "--no-audit", "--no-fund"], UI)
        return
    python = [UV, "run", "--no-sync", "python", "-m"]
    if args.command == "test":
        run(python + ["pytest", "-q"], API)
        run([NPM, "test", "--", "--maxWorkers=1"], UI)
        run([NPM, "run", "build"], UI)
        return
    # Launch the interpreter directly so stopping the launcher also stops the worker.
    interpreter = subprocess.check_output(
        [UV, "run", "--no-sync", "python", "-c", "import sys;print(sys.executable)"],
        cwd=API,
        text=True,
    ).strip()
    child = subprocess.Popen(
        [
            interpreter,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
            "--no-access-log",
        ],
        cwd=API,
        env={**os.environ, "FORJA_CPU_DEMO": "1"},
    )
    try:
        local = build_opener(ProxyHandler({}))
        for _ in range(150):
            if child.poll() is not None:
                raise SystemExit("Worker exited. Check port 8000 and the database lock.")
            try:
                with local.open("http://127.0.0.1:8000/api/v1/landscapes", timeout=1):
                    break
            except URLError:
                time.sleep(0.2)
        else:
            raise SystemExit("Worker did not become ready")
        print("Open http://127.0.0.1:5173/#demo", flush=True)
        subprocess.run(
            [
                "node",
                "node_modules/vite/bin/vite.js",
                "--host",
                "127.0.0.1",
                "--port",
                "5173",
                "--strictPort",
            ],
            env={**os.environ, "FORJA_API_URL": "http://127.0.0.1:8000"},
            cwd=UI,
            check=True,
        )
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
