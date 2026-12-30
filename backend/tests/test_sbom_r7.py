from __future__ import annotations

from pathlib import Path

from scripts.build_sbom import build_sbom


def test_sbom_uses_both_committed_locks_without_registry_credentials() -> None:
    root = Path(__file__).resolve().parents[2]

    first = build_sbom(root, timestamp='2026-08-04T00:00:00+00:00')
    second = build_sbom(root, timestamp='2026-08-04T00:00:00+00:00')

    assert first == second
    assert first['bomFormat'] == 'CycloneDX'
    assert first['specVersion'] == '1.5'
    assert first['metadata']['component']['version'] == '1.0.0'
    assert len(first['components']) > 100
    ecosystems = {
        property_item['value']
        for component in first['components']
        for property_item in component['properties']
        if property_item['name'] == 'forja:ecosystem'
    }
    assert ecosystems == {'python', 'npm'}
    serialized = str(first).lower()
    assert 'registry.npmjs.org' not in serialized
    assert 'authorization' not in serialized
    assert 'integrity' not in serialized
