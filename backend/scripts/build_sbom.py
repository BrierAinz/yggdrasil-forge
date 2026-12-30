"""Build a deterministic CycloneDX inventory from the committed lock files."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5


def _component(name: str, version: str, ecosystem: str, *, development: bool = False) -> dict[str, Any]:
    namespace = 'pypi' if ecosystem == 'python' else 'npm'
    return {
        'type': 'library',
        'bom-ref': f'pkg:{namespace}/{name}@{version}',
        'name': name,
        'version': version,
        'purl': f'pkg:{namespace}/{name}@{version}',
        'properties': [
            {'name': 'forja:ecosystem', 'value': ecosystem},
            {'name': 'forja:development', 'value': str(development).lower()},
        ],
    }


def _python_components(lock_path: Path) -> list[dict[str, Any]]:
    content = lock_path.read_text(encoding='utf-8')
    blocks = re.split(r'(?m)^\[\[package\]\]\s*$', content)[1:]
    components: list[dict[str, Any]] = []
    for block in blocks:
        name_match = re.search(r'(?m)^name = "([^"]+)"$', block)
        version_match = re.search(r'(?m)^version = "([^"]+)"$', block)
        if name_match and version_match:
            components.append(_component(name_match.group(1), version_match.group(1), 'python'))
    return components


def _npm_components(lock_path: Path) -> list[dict[str, Any]]:
    lock = json.loads(lock_path.read_text(encoding='utf-8'))
    components: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for location, package in lock.get('packages', {}).items():
        if not location or not isinstance(package, dict):
            continue
        name = package.get('name')
        if not isinstance(name, str):
            marker = 'node_modules/'
            if marker not in location:
                continue
            name = location.rsplit(marker, 1)[-1]
        version = package.get('version')
        if not isinstance(version, str) or (name, version) in seen:
            continue
        seen.add((name, version))
        components.append(
            _component(name, version, 'npm', development=bool(package.get('dev', False)))
        )
    return components


def build_sbom(project_root: Path, *, timestamp: str | None = None) -> dict[str, Any]:
    root = project_root.resolve()
    python_lock = root / 'backend' / 'uv.lock'
    npm_lock = root / 'frontend' / 'package-lock.json'
    if not python_lock.is_file() or not npm_lock.is_file():
        raise FileNotFoundError('backend/uv.lock and frontend/package-lock.json are required')
    source_digest = hashlib.sha256(python_lock.read_bytes() + npm_lock.read_bytes()).hexdigest()
    components = _python_components(python_lock) + _npm_components(npm_lock)
    components.sort(key=lambda item: (str(item['purl']).lower(), str(item['version'])))
    return {
        'bomFormat': 'CycloneDX',
        'specVersion': '1.5',
        'serialNumber': f'urn:uuid:{uuid5(NAMESPACE_URL, source_digest)}',
        'version': 1,
        'metadata': {
            'timestamp': timestamp or datetime.now(timezone.utc).isoformat(),
            'component': {
                'type': 'application',
                'bom-ref': 'pkg:generic/yggdrasil-forge@1.0.0',
                'name': 'Yggdrasil Forge',
                'version': '1.0.0',
            },
            'properties': [
                {'name': 'forja:lock-digest:sha256', 'value': source_digest},
            ],
        },
        'components': components,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--force', action='store_true')
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists() and not args.force:
        raise FileExistsError(f'refusing to overwrite existing SBOM: {output}')
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = build_sbom(args.project_root)
    output.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + '\n',
        encoding='utf-8',
    )
    print(f"SBOM: {len(payload['components'])} components -> {output}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
