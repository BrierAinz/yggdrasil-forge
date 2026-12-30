from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.import_archive_snapshot import main
from tests.test_archive_imports import _snapshot_fixture


def test_cli_plan_then_apply_uses_explicit_idempotency_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source_root, snapshot_path, _ = _snapshot_fixture(tmp_path)
    monkeypatch.setenv("FORJA_DB_PATH", str(tmp_path / "cli-forja.sqlite3"))
    monkeypatch.setenv("FORJA_ARTIFACTS_DIR", str(tmp_path / "cli-artifacts"))
    relative = snapshot_path.relative_to(source_root).as_posix()

    assert (
        main(
            [
                "--source-root",
                str(source_root),
                "--snapshot",
                relative,
                "--plan",
            ]
        )
        == 0
    )
    plan = json.loads(capsys.readouterr().out)
    assert plan["state"] == "new"
    assert plan["authority"]["human_gates_written"] is False

    assert (
        main(
            [
                "--source-root",
                str(source_root),
                "--snapshot",
                relative,
                "--apply",
                "--idempotency-key",
                "cli-import-rev-2",
            ]
        )
        == 0
    )
    applied = json.loads(capsys.readouterr().out)
    assert applied["status"] == "applied"
    assert applied["human_gates_written"] is False

    assert (
        main(
            [
                "--source-root",
                str(source_root),
                "--snapshot",
                relative,
                "--apply",
                "--idempotency-key",
                "cli-import-rev-2",
            ]
        )
        == 0
    )
    replay = json.loads(capsys.readouterr().out)
    assert replay["replayed"] is True


def test_cli_conflict_returns_exit_two_and_structured_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source_root, snapshot_path, snapshot = _snapshot_fixture(tmp_path)
    monkeypatch.setenv("FORJA_DB_PATH", str(tmp_path / "cli-conflict.sqlite3"))
    monkeypatch.setenv("FORJA_ARTIFACTS_DIR", str(tmp_path / "cli-conflict-artifacts"))
    relative = snapshot_path.relative_to(source_root).as_posix()
    assert (
        main(
            [
                "--source-root",
                str(source_root),
                "--snapshot",
                relative,
                "--apply",
                "--idempotency-key",
                "first",
            ]
        )
        == 0
    )
    capsys.readouterr()

    snapshot["source"]["project_name"] = "mutated"
    changed_path = source_root / "snapshots" / "changed.json"
    changed_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n",
        encoding="utf-8",
    )

    assert (
        main(
            [
                "--source-root",
                str(source_root),
                "--snapshot",
                changed_path.relative_to(source_root).as_posix(),
                "--apply",
                "--idempotency-key",
                "conflict",
            ]
        )
        == 2
    )
    captured = capsys.readouterr()
    error = json.loads(captured.err)
    assert error["schema"] == "forja-archive-import-error/1"
    assert error["error"] == "ArchiveImportConflictError"
