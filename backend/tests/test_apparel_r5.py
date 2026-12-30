from __future__ import annotations

import asyncio
import json
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

from app.application.apparel.editable import (
    EXPECTED_GROUPS,
    ApparelCreateOpenRasterOperator,
    ApparelValidateRoundtripOperator,
)
from app.application.apparel.master import ApparelBuildMasterOperator
from app.application.apparel.operators import (
    ApparelFreezeSourceOperator,
    ApparelValidateDesignOperator,
    sha256_file,
)
from app.application.apparel.recipe import apparel_v1_recipe
from app.application.apparel.review import (
    ApparelBuildReviewBoardOperator,
    ApparelWriteDeliveryOperator,
)
from app.application.pipelines.engine import PipelineEngine
from app.application.pipelines.operators import default_operator_registry
from app.domain.apparel import (
    ApparelConflictError,
    ApparelDesignSpec,
    ApparelValidationError,
)
from app.domain.pipelines import OperatorContext, PipelineStateError
from app.persistence.apparel_repository import ApparelRepository
from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from app.persistence.pipeline_repository import PipelineRepository


def _spec(source_digest: str, *, gates: dict[str, bool] | None = None) -> dict[str, Any]:
    return {
        'project_id': 'studio',
        'collection_id': 'ANI-SKY-01',
        'design_id': 'SKY-004',
        'version': 1,
        'name': 'ASHEN HEIR',
        'approved_source_sha256': source_digest,
        'canvas': {
            'width_px': 240,
            'height_px': 300,
            'dpi': 100,
            'maximum_dimension_cm': 7.62,
            'artwork_maximum_cm': 6.0,
        },
        'colorways': ['light_garment', 'dark_garment'],
        'print_methods': ['DTG', 'DTF'],
        'gate_status': gates or {},
    }


def _context(workspace: Path) -> OperatorContext:
    async def emit(event: str, payload: dict[str, Any]) -> None:
        return None

    async def cancelled() -> bool:
        return False

    return OperatorContext(
        run_id='test-run',
        stage_id='test-stage',
        attempt=1,
        workspace=workspace,
        emit=emit,
        is_cancelled=cancelled,
    )


def _inputs(workspace: Path) -> tuple[dict[str, Any], Path, Path, Path]:
    rng = np.random.default_rng(42)
    rgb = rng.integers(0, 256, size=(120, 80, 3), dtype=np.uint8)
    alpha = np.full((120, 80, 1), 255, dtype=np.uint8)
    source_array = np.concatenate((rgb, alpha), axis=2)
    source = workspace / 'inputs' / 'approved.png'
    restored = workspace / 'inputs' / 'restored.png'
    guide = workspace / 'inputs' / 'guide.png'
    source.parent.mkdir(parents=True)
    image = Image.fromarray(source_array, 'RGBA')
    image.save(source)
    image.resize((320, 480), Image.Resampling.LANCZOS).save(restored)
    image.save(guide)
    inputs = {
        'apparel_spec': _spec(sha256_file(source)),
        'approved_source_path': 'inputs/approved.png',
        'restored_source_path': 'inputs/restored.png',
        'semantic_guide_path': 'inputs/guide.png',
        'art_box_width_px': 200,
        'checkpoint_paths': {
            'approved_source': 'inputs/approved.png',
            'restored_source': 'inputs/restored.png',
            'semantic_guide': 'inputs/guide.png',
        },
    }
    return inputs, source, restored, guide


def test_apparel_spec_validates_physical_canvas_and_fingerprint(tmp_path: Path) -> None:
    source = tmp_path / 'source.png'
    Image.new('RGBA', (2, 2), 'black').save(source)
    spec = ApparelDesignSpec.from_dict(_spec(sha256_file(source)))

    assert spec.canvas.maximum_dimension_cm == 7.62
    assert len(spec.fingerprint) == 64
    broken = spec.to_dict()
    broken['canvas']['maximum_dimension_cm'] = 50
    with pytest.raises(ApparelValidationError, match='imply'):
        ApparelDesignSpec.from_dict(broken)
    unsafe = spec.to_dict()
    unsafe['gate_status'] = {'physical_sample': True}
    with pytest.raises(ApparelValidationError, match='append-only'):
        ApparelDesignSpec.from_dict(unsafe)
    weakened = spec.to_dict()
    weakened['release_gates'] = ['reviewer_art_approved']
    with pytest.raises(ApparelValidationError, match='mandatory'):
        ApparelDesignSpec.from_dict(weakened)


def test_apparel_repository_versions_and_append_only_approvals(tmp_path: Path) -> None:
    source = tmp_path / 'source.png'
    Image.new('RGBA', (2, 2), 'black').save(source)
    database = Database(tmp_path / 'forja.sqlite3')
    repository = ApparelRepository(database)
    repository.register_project('studio', 'PROMETEO × Brier Goods')
    repository.register_collection('studio', 'ANI-SKY-01', 'Sky Atlas')
    spec = ApparelDesignSpec.from_dict(_spec(sha256_file(source)))
    repository.save_design(spec)
    repository.save_design(spec)
    artifact = ArtifactStore(database, tmp_path / 'store').put_file(source, kind='input')

    changed = spec.to_dict()
    changed['name'] = 'DIFFERENT'
    with pytest.raises(ApparelConflictError):
        repository.save_design(ApparelDesignSpec.from_dict(changed))

    approved_challenge = repository.create_human_challenge(
        project_id='studio',
        design_id='SKY-004',
        design_version=1,
        gate_name='reviewer_art_approved',
        decision='approved',
        artifact_digest=artifact.digest,
        comment=None,
        pipeline_run_id=None,
        transport_actor_id='local:loopback',
    )
    approved = repository.record_approval(
        project_id='studio',
        design_id='SKY-004',
        design_version=1,
        gate_name='reviewer_art_approved',
        decision='approved',
        actor_id='human:local-relay:user',
        actor_type='human',
        artifact_digest=artifact.digest,
        evidence={'record': 'approval.md', 'api_key': 'must-not-persist'},
        assurance_level='verified',
        authentication_method='local_relay_approval',
        attestation_provider='local_relay',
        attestation_id='approval_0000000000000001',
        human_challenge_id=approved_challenge['challenge_id'],
        relay_run_id='local_0000000000000001',
    )
    rejected_challenge = repository.create_human_challenge(
        project_id='studio',
        design_id='SKY-004',
        design_version=1,
        gate_name='reviewer_art_approved',
        decision='rejected',
        artifact_digest=artifact.digest,
        comment=None,
        pipeline_run_id=None,
        transport_actor_id='local:loopback',
    )
    repository.record_approval(
        project_id='studio',
        design_id='SKY-004',
        design_version=1,
        gate_name='reviewer_art_approved',
        decision='rejected',
        actor_id='human:local-relay:user',
        actor_type='human',
        artifact_digest=artifact.digest,
        assurance_level='verified',
        authentication_method='local_relay_approval',
        attestation_provider='local_relay',
        attestation_id='approval_0000000000000002',
        human_challenge_id=rejected_challenge['challenge_id'],
        relay_run_id='local_0000000000000001',
    )
    readiness = repository.readiness('studio', 'SKY-004')

    assert approved['evidence'] == {'record': 'approval.md', 'api_key': '[REDACTED]'}
    assert approved['actor_id'] == 'human:local-relay:user'
    assert approved['actor_type'] == 'human'
    assert approved['assurance_level'] == 'verified'
    assert approved['authentication_method'] == 'local_relay_approval'
    assert approved['attestation_provider'] == 'local_relay'
    assert approved['attestation_id'] == 'approval_0000000000000001'
    assert approved['decision_id']
    assert readiness['gate_status']['reviewer_art_approved'] is False
    assert len(readiness['approvals']) == 2
    assert repository.list_projects()[0]['collections'] == 1
    assert repository.list_projects()[0]['designs'] == 1
    assert repository.list_collections('studio')[0]['designs'] == 1

    source_v2 = tmp_path / 'source-v2.png'
    Image.new('RGBA', (2, 2), 'white').save(source_v2)
    artifact_v2 = ArtifactStore(database, tmp_path / 'store').put_file(
        source_v2, kind='input'
    )
    version_two = spec.to_dict()
    version_two['version'] = 2
    version_two['approved_source_sha256'] = artifact_v2.digest
    repository.save_design(ApparelDesignSpec.from_dict(version_two))
    with database.transaction() as connection:
        connection.execute(
            'INSERT INTO apparel_approvals('
            'approval_id, project_id, design_id, design_version, gate_name, decision, '
            'authority, artifact_digest, comment, evidence_json, created_iso, '
            'decision_id, actor_id, actor_type, assurance_level, authentication_method, '
            'attestation_provider, attestation_id'
            ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (
                'legacy-art-approval',
                'studio',
                'SKY-004',
                2,
                'reviewer_art_approved',
                'approved',
                'Reviewer',
                artifact_v2.digest,
                None,
                '{}',
                '2026-08-08T00:00:00+00:00',
                'legacy-human-decision',
                'local:loopback',
                'human',
                'verified',
                'local_relay_approval',
                'local_relay',
                'approval_ffffffffffffffff',
            ),
        )

    assert repository.readiness('studio', 'SKY-004', 2)['gate_status'] == {}
    with pytest.raises(ApparelConflictError, match='does not match'):
        repository.record_approval(
            project_id='studio',
            design_id='SKY-004',
            design_version=2,
            gate_name='reviewer_art_approved',
            decision='approved',
            actor_id='local:loopback',
            actor_type='human',
            artifact_digest=artifact.digest,
        )


def test_master_build_is_exact_deterministic_and_preserves_alpha(tmp_path: Path) -> None:
    inputs, _, _, _ = _inputs(tmp_path)
    context = _context(tmp_path)
    validated = asyncio.run(ApparelValidateDesignOperator().execute(context, inputs))
    inputs.update(validated.outputs)
    frozen = asyncio.run(ApparelFreezeSourceOperator().execute(context, inputs))
    inputs.update(frozen.outputs)

    first = asyncio.run(ApparelBuildMasterOperator().execute(context, inputs))
    manifest = json.loads(
        context.resolve_path(first.outputs['master_manifest_path']).read_text(encoding='utf-8')
    )
    first_hashes = {item['role']: item['sha256'] for item in manifest['files']}
    second = asyncio.run(ApparelBuildMasterOperator().execute(context, inputs))
    repeated = json.loads(
        context.resolve_path(second.outputs['master_manifest_path']).read_text(encoding='utf-8')
    )

    assert manifest['partition'] == {
        'exact_pixel_percent': 100.0,
        'alpha_equal_percent': 100.0,
    }
    assert manifest['light_alpha']['size'] == [240, 300]
    assert manifest['light_alpha']['corner_alpha'] == [0, 0, 0, 0]
    assert first_hashes == {item['role']: item['sha256'] for item in repeated['files']}


def _built_inputs(tmp_path: Path) -> tuple[OperatorContext, dict[str, Any]]:
    inputs, _, _, _ = _inputs(tmp_path)
    context = _context(tmp_path)
    inputs.update(asyncio.run(ApparelValidateDesignOperator().execute(context, inputs)).outputs)
    inputs.update(asyncio.run(ApparelFreezeSourceOperator().execute(context, inputs)).outputs)
    inputs.update(asyncio.run(ApparelBuildMasterOperator().execute(context, inputs)).outputs)
    return context, inputs


def test_openraster_has_ten_semantic_groups_and_is_reproducible(tmp_path: Path) -> None:
    context, inputs = _built_inputs(tmp_path)
    first = asyncio.run(ApparelCreateOpenRasterOperator().execute(context, inputs))
    ora = context.resolve_path(first.outputs['ora_path'])
    first_bytes = ora.read_bytes()
    asyncio.run(ApparelCreateOpenRasterOperator().execute(context, inputs))

    assert ora.read_bytes() == first_bytes
    with zipfile.ZipFile(ora) as archive:
        assert archive.namelist()[0] == 'mimetype'
        xml = archive.read('stack.xml').decode('utf-8')
        assert all(group in xml for group in EXPECTED_GROUPS)
        assert archive.read('mimetype') == b'image/openraster'


def _fake_kra(path: Path, merged: Path) -> None:
    groups = ''.join(f'<grouplayer name="{name}" />' for name in EXPECTED_GROUPS)
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('maindoc.xml', f'<DOC>{groups}</DOC>')
        archive.writestr('mergedimage.png', merged.read_bytes())
        archive.writestr('preview.png', merged.read_bytes())


def test_roundtrip_review_and_delivery_remain_blocked_for_external_gates(
    tmp_path: Path,
) -> None:
    context, inputs = _built_inputs(tmp_path)
    editable_dir = tmp_path / 'artifacts' / 'apparel' / 'SKY-004' / 'editable'
    editable_dir.mkdir(parents=True, exist_ok=True)
    light = context.resolve_path(inputs['master_paths']['light_master'])
    exported = editable_dir / 'exported.png'
    exported.write_bytes(light.read_bytes())
    kra = editable_dir / 'master.kra'
    _fake_kra(kra, light)
    inputs.update(
        {
            'kra_path': kra.relative_to(tmp_path).as_posix(),
            'krita_export_path': exported.relative_to(tmp_path).as_posix(),
            'ora_path': 'artifacts/apparel/SKY-004/editable/master.ora',
        }
    )
    (tmp_path / inputs['ora_path']).write_bytes(b'ora')

    validation = asyncio.run(ApparelValidateRoundtripOperator().execute(context, inputs))
    inputs.update(validation.outputs)
    review = asyncio.run(ApparelBuildReviewBoardOperator().execute(context, inputs))
    inputs.update(review.outputs)
    delivery = asyncio.run(ApparelWriteDeliveryOperator().execute(context, inputs))
    manifest = json.loads(
        context.resolve_path(delivery.outputs['delivery_manifest_path']).read_text(
            encoding='utf-8'
        )
    )

    assert validation.outputs['editable_status'] == 'validated_layered_master'
    assert manifest['digital_master_validated'] is True
    assert manifest['commercial_release_authorized'] is False
    assert set(manifest['release']['missing_gates']) == set(
        ApparelDesignSpec.from_dict(inputs['apparel_spec']).release_gates
    )


def test_apparel_recipe_plans_human_and_external_gates(tmp_path: Path) -> None:
    inputs, _, _, _ = _inputs(tmp_path)
    database = Database(tmp_path / 'forja.sqlite3')
    engine = PipelineEngine(
        PipelineRepository(database),
        default_operator_registry(),
        ArtifactStore(database, tmp_path / 'store'),
        tmp_path / 'workspaces',
    )
    missing = engine.plan(apparel_v1_recipe(), inputs)
    ready = engine.plan(
        apparel_v1_recipe(),
        inputs,
        gate_status={
            'reviewer_direction_approved': True,
            'reviewer_art_approved': True,
            'reviewer_technical_approved': True,
            'commercial_rights': True,
            'supplier_specification': True,
            'physical_sample': True,
        },
    )

    assert 'reviewer_art_approved' in missing['missing_gates']
    assert ready['missing_gates'] == []
    assert ready['recipe_id'] == 'apparel-v1'
    with pytest.raises(PipelineStateError, match='auditable decisions'):
        engine.create_run(
            apparel_v1_recipe(),
            inputs,
            gate_status={'reviewer_art_approved': True},
        )


def test_atelier_api_registers_design_and_keeps_release_blocked(
    client: Any,
    tmp_path: Path,
) -> None:
    source = tmp_path / 'source.png'
    Image.new('RGBA', (2, 2), 'black').save(source)
    assert client.post(
        '/api/v1/atelier/projects',
        json={'project_id': 'studio', 'name': 'PROMETEO × Brier Goods'},
    ).status_code == 201
    assert client.post(
        '/api/v1/atelier/collections',
        json={
            'project_id': 'studio',
            'collection_id': 'ANI-SKY-01',
            'name': 'Sky Atlas',
        },
    ).status_code == 201
    created = client.post('/api/v1/atelier/designs', json={'spec': _spec(sha256_file(source))})
    uploaded = client.post(
        '/api/v1/atelier/uploads',
        data={
            'project_id': 'studio',
            'design_id': 'SKY-004',
            'role': 'approved_source',
        },
        files={'asset': ('source.png', source.read_bytes(), 'image/png')},
    )
    from app.routers import apparel as apparel_router

    run, _ = apparel_router.runtime.engine.create_run(
        apparel_v1_recipe(), {'apparel_spec': _spec(sha256_file(source))}
    )
    legacy_projection = apparel_router.runtime.engine.update_gates(
        run['run_id'],
        {'reviewer_art_approved': True},
        authority='Reviewer',
        evidence={'action': 'legacy_promote_candidate'},
    )
    decision = {
        'project_id': 'studio',
        'design_id': 'SKY-004',
        'design_version': 1,
        'decision': 'approved',
        'artifact_digest': sha256_file(source),
        'pipeline_run_id': run['run_id'],
    }
    spoofed = client.post(
        '/api/v1/atelier/approvals/art',
        json={**decision, 'authority': 'Reviewer'},
    )
    generic_human_gate = client.post(
        '/api/v1/atelier/approvals',
        json={**decision, 'gate_name': 'reviewer_art_approved'},
    )
    generic_pipeline_gate = client.post(
        f"/api/v1/pipelines/runs/{run['run_id']}/gates",
        json={'gate_status': {'reviewer_future_approval': True}, 'evidence': {}},
    )
    wrong_artifact = client.post(
        '/api/v1/atelier/approvals/human/challenges',
        json={
            **decision,
            'gate_name': 'reviewer_art_approved',
            'artifact_digest': 'b' * 64,
        },
    )
    technical_without_run = client.post(
        '/api/v1/atelier/approvals/human/challenges',
        json={
            **{key: value for key, value in decision.items() if key != 'pipeline_run_id'},
            'gate_name': 'reviewer_technical_approved',
        },
    )
    challenge = client.post(
        '/api/v1/atelier/approvals/human/challenges',
        json={**decision, 'gate_name': 'reviewer_art_approved'},
    )
    approval = client.post(
        '/api/v1/atelier/approvals/art',
        json=decision,
    )
    readiness = client.get('/api/v1/atelier/designs/studio/SKY-004/readiness')

    assert created.status_code == 201
    assert client.get('/api/v1/atelier/projects').json()[0]['designs'] == 1
    assert client.get('/api/v1/atelier/collections?project_id=studio').json()[0][
        'collection_id'
    ] == 'ANI-SKY-01'
    assert uploaded.status_code == 201
    assert uploaded.json()['sha256'] == sha256_file(source)
    assert uploaded.json()['workspace'] == 'atelier/studio/SKY-004'
    assert (tmp_path / 'workspaces' / uploaded.json()['workspace'] / uploaded.json()['path']).is_file()
    assert spoofed.status_code == 422
    assert generic_human_gate.status_code == 422
    assert generic_pipeline_gate.status_code == 422
    assert wrong_artifact.status_code == 409
    assert technical_without_run.status_code == 422
    assert legacy_projection['gate_status'] == {}
    assert challenge.status_code == 201
    assert challenge.json()['provider'] == 'local_relay'
    assert challenge.json()['relay_request']['risk'] == 'privileged'
    assert challenge.json()['relay_request']['requested_by'] == 'forja:local:loopback'
    assert challenge.json()['relay_request']['action'].startswith(
        'forja:apparel:human-decision:v1:'
    )
    assert approval.status_code == 422
    assert readiness.status_code == 200
    assert readiness.json()['gate_status'].get('reviewer_art_approved') is None
    assert readiness.json()['release_ready'] is False
    assert apparel_router.runtime.repository.gate_status(run['run_id']).get(
        'reviewer_art_approved'
    ) is None
