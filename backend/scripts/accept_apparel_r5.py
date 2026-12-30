"""Prepare the real SKY-004 R5 run and emit human-review challenges."""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

from app.application.apparel.operators import sha256_file
from app.application.apparel.recipe import apparel_v1_recipe
from app.application.pipelines.engine import PipelineEngine
from app.application.pipelines.operators import default_operator_registry
from app.domain.apparel import ApparelDesignSpec
from app.persistence.apparel_repository import ApparelRepository
from app.persistence.artifacts import ArtifactStore
from app.persistence.atomic import atomic_write_json
from app.persistence.database import Database
from app.persistence.pipeline_repository import PipelineRepository

SOURCE_ASSETS = {
    'approved': Path('08_Master_Work/00_Source/SKY-004_A3_refined-approved_rgba_v003.png'),
    'restored': Path(
        '08_Master_Work/00_Source/SKY-004_A3_v003_realesrgan-x4plus-anime_v001.png'
    ),
    'guide': Path(
        '08_Master_Work/01_Components/00_Guides/'
        'SKY-004_component-guide_Maki-sword_rgba_v001.png'
    ),
}


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, required=True)
    parser.add_argument('--logo-path', type=Path, required=True)
    parser.add_argument('--output-root', type=Path, required=True)
    return parser.parse_args()


def _require_sources(root: Path) -> dict[str, Path]:
    resolved = {name: (root / relative).resolve() for name, relative in SOURCE_ASSETS.items()}
    missing = [str(SOURCE_ASSETS[name]) for name, path in resolved.items() if not path.is_file()]
    if missing:
        raise FileNotFoundError(f'SKY-004 acceptance sources are missing: {missing}')
    return resolved


def _copy_inputs(sources: dict[str, Path], workspace: Path) -> dict[str, str]:
    target_dir = workspace / 'inputs'
    target_dir.mkdir(parents=True, exist_ok=True)
    copied: dict[str, str] = {}
    for role in ('approved', 'restored', 'guide', 'logo'):
        target = target_dir / f'{role}{sources[role].suffix.lower()}'
        shutil.copy2(sources[role], target)
        copied[role] = target.relative_to(workspace).as_posix()
    return copied


async def _run(
    source_root: Path, logo_path: Path, output_root: Path
) -> dict[str, Any]:
    sources = _require_sources(source_root.resolve())
    sources['logo'] = logo_path.resolve()
    if not sources['logo'].is_file():
        raise FileNotFoundError(f'official collaboration logo is missing: {logo_path}')
    output_root = output_root.resolve()
    if output_root.exists() and any(output_root.iterdir()):
        raise FileExistsError(f'acceptance output must be empty: {output_root}')
    output_root.mkdir(parents=True, exist_ok=True)

    database = Database(output_root / 'forja.sqlite3')
    repository = PipelineRepository(database)
    workspace_root = output_root / 'workspaces'
    workspace = workspace_root / 'sky-004'
    copied = _copy_inputs(sources, workspace)
    artifacts = ArtifactStore(database, output_root / 'artifact-store')
    engine = PipelineEngine(
        repository,
        default_operator_registry(),
        artifacts,
        workspace_root,
    )
    approved_digest = sha256_file(sources['approved'])
    artifacts.put_file(sources['approved'], kind='input')
    spec = ApparelDesignSpec.from_dict(
        {
            'project_id': 'studio',
            'collection_id': 'ANI-SKY-01',
            'design_id': 'SKY-004',
            'version': 1,
            'name': 'ASHEN HEIR',
            'approved_source_sha256': approved_digest,
            'canvas': {
                'width_px': 5316,
                'height_px': 5906,
                'dpi': 300,
                'maximum_dimension_cm': 50.0041,
                'artwork_maximum_cm': 45.0088,
            },
            'colorways': ['light_garment', 'dark_garment'],
            'print_methods': ['DTG', 'DTF'],
            'gate_status': {},
        }
    )
    apparel = ApparelRepository(database)
    apparel.register_project('studio', 'PROMETEO x Brier Goods')
    apparel.register_collection('studio', 'ANI-SKY-01', 'Sky Atlas')
    apparel.save_design(spec)

    inputs = {
        'apparel_spec': spec.to_dict(),
        'approved_source_path': copied['approved'],
        'restored_source_path': copied['restored'],
        'semantic_guide_path': copied['guide'],
        'collaboration_logo_path': copied['logo'],
        'checkpoint_paths': {
            'approved_source': copied['approved'],
            'restored_source': copied['restored'],
            'semantic_guide': copied['guide'],
            'collaboration_logo': copied['logo'],
        },
        'krita_timeout_seconds': 600,
    }
    run, deduplicated = engine.create_run(apparel_v1_recipe(), inputs, workspace='sky-004')
    if deduplicated:
        raise RuntimeError('fresh acceptance unexpectedly deduplicated a run')
    run_id = str(run['run_id'])
    first = await engine.execute_run(run_id)
    if first['status'] != 'blocked' or first['error'] != {
        'code': 'missing_gates',
        'gates': ['reviewer_direction_approved'],
    }:
        raise RuntimeError(f'direction gate did not block as expected: {first["error"]}')

    challenge_specs = (
        (
            'reviewer_direction_approved',
            'R5 preflight: approve the exact SKY-004 direction on the immutable source.',
        ),
        (
            'reviewer_art_approved',
            'R5 preflight: approve the exact SKY-004 artwork on the immutable source.',
        ),
    )
    challenges: list[dict[str, Any]] = []
    for gate, comment in challenge_specs:
        challenge = apparel.create_human_challenge(
            project_id=spec.project_id,
            design_id=spec.design_id,
            design_version=spec.version,
            gate_name=gate,
            decision='approved',
            artifact_digest=approved_digest,
            comment=comment,
            pipeline_run_id=run_id,
            transport_actor_id='script:accept-apparel-r5',
        )
        challenges.append(
            {
                'gate_name': gate,
                'comment': comment,
                'challenge_id': challenge['challenge_id'],
                'nonce': challenge['nonce'],
                'expires_iso': challenge['expires_iso'],
                'canonical_sha256': challenge['canonical_sha256'],
                'relay_request': challenge['relay_request'],
            }
        )

    report = {
        'schema': 'forja-r5-human-review-preflight/1',
        'design_id': spec.design_id,
        'design_version': spec.version,
        'run_id': run_id,
        'recipe_id': first['recipe_id'],
        'recipe_version': first['recipe_version'],
        'recipe_fingerprint': first['recipe_fingerprint'],
        'status': first['status'],
        'blocked_at_gate': 'reviewer_direction_approved',
        'source_sha256': approved_digest,
        'collaboration_logo_sha256': sha256_file(sources['logo']),
        'human_challenges': challenges,
        'database_quick_check': database.quick_check(),
        'prepared': True,
        'passed': False,
        'next_step': (
            'Request and explicitly decide each relay_request in a Local Relay run bound '
            'to this Forja workspace, then consume the returned run and approval IDs '
            'through the Atelier API. This script never fabricates human authority.'
        ),
    }
    atomic_write_json(output_root / 'human-approval-requests.json', challenges)
    atomic_write_json(output_root / 'acceptance-report.json', report)
    return report


def main() -> int:
    arguments = _arguments()
    report = asyncio.run(
        _run(arguments.source_root, arguments.logo_path, arguments.output_root)
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
