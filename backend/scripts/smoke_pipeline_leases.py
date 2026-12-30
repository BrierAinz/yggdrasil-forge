"""Two-process smoke test for expiring pipeline execution leases.

This script uses only a temporary SQLite database. It does not execute a
pipeline operator or acquire GPU resources.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.application.pipelines.engine import PipelineEngine  # noqa: E402
from app.application.pipelines.operators import (  # noqa: E402
    default_operator_registry,
    synthetic_recipe,
)
from app.persistence.artifacts import ArtifactStore  # noqa: E402
from app.persistence.database import Database  # noqa: E402
from app.persistence.pipeline_repository import PipelineRepository  # noqa: E402


LEASE_TOKEN = "p1c-smoke-owner"
LEASE_TTL_SECONDS = 0.40
HEARTBEAT_SECONDS = 0.10


def _child(db_path: Path, run_id: str) -> int:
    repository = PipelineRepository(Database(db_path))
    claimed = repository.claim_run(
        run_id,
        LEASE_TOKEN,
        ttl_seconds=LEASE_TTL_SECONDS,
    )
    print("CLAIMED" if claimed else "NOT_CLAIMED", flush=True)
    if not claimed:
        return 2
    while True:
        time.sleep(HEARTBEAT_SECONDS)
        repository.renew_run_lease(
            run_id,
            LEASE_TOKEN,
            ttl_seconds=LEASE_TTL_SECONDS,
        )


def _parent() -> int:
    with tempfile.TemporaryDirectory(prefix="forja-p1c-smoke-") as raw_root:
        root = Path(raw_root)
        db_path = root / "forja.sqlite3"
        database = Database(db_path)
        repository = PipelineRepository(database)
        engine = PipelineEngine(
            repository,
            default_operator_registry(),
            ArtifactStore(database, root / "artifacts"),
            root / "workspaces",
        )
        run, _deduplicated = engine.create_run(
            synthetic_recipe(),
            {"value": "two-process-smoke"},
            force=True,
        )
        run_id = str(run["run_id"])

        child = subprocess.Popen(
            [
                sys.executable,
                "-u",
                str(Path(__file__).resolve()),
                "--child",
                str(db_path),
                run_id,
            ],
            cwd=BACKEND_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            if child.stdout is None:
                raise RuntimeError("child stdout pipe was not created")
            claimed = child.stdout.readline().strip()
            if claimed != "CLAIMED":
                stderr = child.stderr.read() if child.stderr is not None else ""
                raise RuntimeError(f"child failed to claim: {claimed!r}; {stderr}")

            # This is longer than the original TTL. Only heartbeats keep the
            # owner live, so another process must not recover it.
            time.sleep(0.70)
            if repository.recover_orphans() != []:
                raise RuntimeError("live owner was recovered as an orphan")
            live = repository.get_run(run_id, include_stages=False)
            if live["status"] != "running" or live["lease_active"] is not True:
                raise RuntimeError(f"live lease state is invalid: {live}")
            print("LIVE_OWNER_PRESERVED", flush=True)
        finally:
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)

        # The heartbeat process is gone. After its final lease expires, another
        # process can safely recover the abandoned run.
        time.sleep(0.55)
        recovered = repository.recover_orphans()
        expired = repository.get_run(run_id, include_stages=False)
        if recovered != [run_id]:
            raise RuntimeError(f"expired owner was not recovered: {recovered}")
        if expired["status"] != "paused" or expired["lease_active"]:
            raise RuntimeError(f"expired lease state is invalid: {expired}")
        print("EXPIRED_OWNER_RECOVERED", flush=True)
        print("P1C_TWO_PROCESS_SMOKE_OK", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--child", action="store_true")
    parser.add_argument("db_path", nargs="?")
    parser.add_argument("run_id", nargs="?")
    args = parser.parse_args()
    if args.child:
        if args.db_path is None or args.run_id is None:
            parser.error("--child requires db_path and run_id")
        return _child(Path(args.db_path), args.run_id)
    return _parent()


if __name__ == "__main__":
    raise SystemExit(main())
