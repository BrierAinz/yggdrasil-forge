"""R10 property and failure-injection gates for the 1.0 release."""

from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from app.adapters.providers.local_tools import ManifestDeliveryProvider
from app.domain.apparel import APPAREL_WORKFLOW_GATES, ApparelDesignSpec
from app.domain.pipelines import OperatorContext, WorkspaceViolationError
from app.persistence import atomic
from app.persistence.database import Database


SAFE_ID = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", fullmatch=True)
SAFE_LABELS = st.lists(
    st.from_regex(r"[a-z][a-z0-9_-]{0,20}", fullmatch=True),
    min_size=1,
    max_size=6,
    unique=True,
)


def _spec(**overrides: Any) -> ApparelDesignSpec:
    value: dict[str, Any] = {
        "project_id": "studio",
        "collection_id": "ANI-SKY-01",
        "design_id": "SKY-004",
        "version": 1,
        "name": "ASHEN HEIR",
        "approved_source_sha256": "a" * 64,
        "canvas": {
            "width_px": 3000,
            "height_px": 3000,
            "dpi": 300,
            "maximum_dimension_cm": 25.4,
            "artwork_maximum_cm": 24.0,
        },
        "colorways": ["light", "dark"],
        "print_methods": ["DTG"],
        "gate_status": {},
    }
    value.update(overrides)
    return ApparelDesignSpec.from_dict(value)


@given(
    project_id=SAFE_ID,
    collection_id=SAFE_ID,
    design_id=SAFE_ID,
    colorways=SAFE_LABELS,
    print_methods=SAFE_LABELS,
)
@settings(max_examples=80)
def test_design_manifest_roundtrip_and_fingerprint_are_canonical(
    project_id: str,
    collection_id: str,
    design_id: str,
    colorways: list[str],
    print_methods: list[str],
) -> None:
    original = _spec(
        project_id=project_id,
        collection_id=collection_id,
        design_id=design_id,
        colorways=colorways,
        print_methods=print_methods,
    )
    restored = ApparelDesignSpec.from_dict(original.to_dict())

    assert restored == original
    assert restored.fingerprint == original.fingerprint
    assert len(original.fingerprint) == 64


@given(approved=st.sets(st.sampled_from(APPAREL_WORKFLOW_GATES)))
def test_release_state_property_only_passes_with_every_mandatory_gate(
    approved: set[str],
) -> None:
    spec = _spec()
    status = {gate: gate in approved for gate in APPAREL_WORKFLOW_GATES}
    readiness = spec.readiness(status)
    expected = [gate for gate in spec.release_gates if gate not in approved]

    assert readiness["missing_gates"] == expected
    assert readiness["release_ready"] is (not expected)


@given(
    segments=st.lists(
        st.from_regex(r"[A-Za-z0-9][A-Za-z0-9_-]{0,20}", fullmatch=True),
        min_size=1,
        max_size=5,
    )
)
@settings(deadline=None)
def test_workspace_path_property_keeps_relative_paths_inside(segments: list[str]) -> None:
    with tempfile.TemporaryDirectory() as directory:
        workspace = Path(directory).resolve()
        context = OperatorContext("run", "stage", 1, workspace, None, None)  # type: ignore[arg-type]
        relative = Path(*segments) / "artifact.bin"
        resolved = context.resolve_path(relative)

        assert resolved.relative_to(workspace).as_posix() == relative.as_posix()


@given(depth=st.integers(min_value=1, max_value=8), name=SAFE_ID)
@settings(deadline=None)
def test_workspace_path_property_rejects_parent_traversal(depth: int, name: str) -> None:
    with tempfile.TemporaryDirectory() as directory:
        workspace = Path(directory).resolve() / "workspace"
        workspace.mkdir()
        context = OperatorContext("run", "stage", 1, workspace, None, None)  # type: ignore[arg-type]
        malicious = Path(*([".."] * depth)) / f"{name}.bin"

        with pytest.raises(WorkspaceViolationError):
            context.resolve_path(malicious)


@given(content=st.binary(max_size=8192))
@settings(
    max_examples=40,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
def test_delivery_manifest_hashes_arbitrary_bytes_and_redacts(content: bytes) -> None:
    with tempfile.TemporaryDirectory() as directory:
        workspace = Path(directory)
        source = workspace / "artifacts" / "master.bin"
        source.parent.mkdir()
        source.write_bytes(content)
        result = asyncio.run(
            ManifestDeliveryProvider().execute(
                "export_delivery",
                {
                    "artifacts": ["artifacts/master.bin"],
                    "metadata": {"api_key": "never-publish", "design": "SKY-004"},
                },
                workspace,
            )
        )
        manifest = json.loads(result.artifacts[0].path.read_text(encoding="utf-8"))

        assert result.outputs["path"] == "exports/MANIFEST.json"
        assert manifest["files"][0]["path"] == "artifacts/master.bin"
        assert manifest["files"][0]["sha256"] == hashlib.sha256(content).hexdigest()
        assert manifest["files"][0]["size_bytes"] == len(content)
        assert manifest["metadata"] == {"api_key": "[REDACTED]", "design": "SKY-004"}


def test_disk_full_during_atomic_write_preserves_previous_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "manifest.json"
    target.write_text('{"release": "safe"}', encoding="utf-8")

    def disk_full(_descriptor: int) -> None:
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr("app.persistence.atomic.os.fsync", disk_full)
    with pytest.raises(OSError) as failure:
        atomic.atomic_write_json(target, {"release": "unsafe"})

    assert failure.value.errno == errno.ENOSPC
    assert target.read_text(encoding="utf-8") == '{"release": "safe"}'
    assert list(tmp_path.glob(".manifest.json.*.tmp")) == []


def test_corrupt_backup_is_rejected_without_replacing_live_database(tmp_path: Path) -> None:
    database = Database(tmp_path / "forja.sqlite3")
    database.migrate()
    with database.transaction() as connection:
        connection.execute("CREATE TABLE release_probe(value TEXT NOT NULL)")
        connection.execute("INSERT INTO release_probe(value) VALUES ('live')")
    corrupt = tmp_path / "corrupt.sqlite3"
    corrupt.write_bytes(b"not a sqlite database")

    with pytest.raises((sqlite3.DatabaseError, ValueError)):
        database.restore_backup(corrupt)

    with database.connect() as connection:
        value = connection.execute("SELECT value FROM release_probe").fetchone()[0]
    assert value == "live"
