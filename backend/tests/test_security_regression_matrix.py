from __future__ import annotations

import re
from pathlib import Path


def test_security_regression_matrix_references_existing_tests_and_all_v1_controls() -> None:
    root = Path(__file__).resolve().parents[2]
    matrix = (root / 'Docs' / 'SECURITY_REGRESSION_MATRIX.md').read_text(
        encoding='utf-8'
    )
    required_controls = (
        'Host allowlist',
        'Origin / CSRF',
        'CORS preflight',
        'WebSocket Host / Origin',
        'WebSocket job identity',
        'Relay attestations',
        'Path traversal',
        'Symlink escape',
        'Secret redaction',
        'Migration integrity',
        'Artifact SHA',
        'Idempotency reuse',
        'Stale worker writes',
        'Foreign provider jobs',
        'Commercial release authority',
    )
    assert all(f'| {control} |' in matrix for control in required_controls)

    references = re.findall(
        r'`(backend/tests/[A-Za-z0-9_]+\.py)::([A-Za-z0-9_]+)`', matrix
    )
    assert len(references) >= len(required_controls)
    for relative, test_name in references:
        path = root / relative
        assert path.is_file(), relative
        source = path.read_text(encoding='utf-8')
        assert re.search(rf'(?:async\s+)?def\s+{re.escape(test_name)}\s*\(', source), (
            f'{relative} does not define {test_name}'
        )
