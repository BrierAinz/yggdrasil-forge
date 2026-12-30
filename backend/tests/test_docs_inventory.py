"""Executable inventory and safety boundaries for the Framework v1 docs."""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "Docs"
REQUIRED = {path.name for path in DOCS.glob("*.md")}
assert {"ARCHITECTURE.md", "PERSISTENCE.md", "SECURITY.md", "PROVIDERS.md", "PIPELINES.md"} <= REQUIRED


def _read(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


def test_required_operational_documents_exist_and_are_indexed() -> None:
    missing = sorted(name for name in REQUIRED if not (DOCS / name).is_file())
    assert missing == []

    index = _read("README.md")
    unindexed = sorted(name for name in REQUIRED - {"README.md"} if f"]({name})" not in index)
    assert unindexed == []


def test_required_docs_have_no_broken_local_markdown_links() -> None:
    broken: list[str] = []
    for name in sorted(REQUIRED):
        targets = re.findall(r"\[[^]]*\]\(([^)]+)\)", _read(name))
        for target in targets:
            if "://" in target or target.startswith("#"):
                continue
            path = (DOCS / target.split("#", 1)[0]).resolve()
            if not path.exists():
                broken.append(f"{name}: {target}")
    assert broken == []


def test_docs_preserve_baseline_and_open_gate_boundaries() -> None:
    assert "schema 18" in _read("PERSISTENCE.md")
    assert "EXPLICIT GPU AUTHORIZATION REQUIRED" in _read("GPU_RUNBOOK.md")
    assert "/api/v1/readiness" in _read("DOCKER_RUNBOOK.md")
    assert "Never guess or submit a duplicate" in _read("RECOVERY_RUNBOOK.md")
