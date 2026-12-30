from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.application.apparel.promotion import (
    apply_apparel_promotion,
    invalidate_apparel_decisions,
)
from app.application.apparel.recipe import apparel_v1_recipe
from app.application.pipelines.engine import PipelineEngine
from app.application.pipelines.operators import default_operator_registry
from app.application.pipelines.runtime import PipelineRuntime
from app.domain.apparel import ApparelDesignSpec
from app.persistence.apparel_repository import ApparelRepository
from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from app.persistence.pipeline_repository import PipelineRepository
from app.routers import apparel as apparel_router
from app.services.review_inbox import review_inbox


def _spec(
    source_sha256: str,
    *,
    collection_id: str,
    design_id: str,
    version: int = 1,
    name: str = 'Review design',
) -> dict[str, Any]:
    return {
        'project_id': 'studio',
        'collection_id': collection_id,
        'design_id': design_id,
        'version': version,
        'name': name,
        'approved_source_sha256': source_sha256,
        'canvas': {
            'width_px': 240,
            'height_px': 300,
            'dpi': 100,
            'maximum_dimension_cm': 7.62,
            'artwork_maximum_cm': 6.0,
        },
        'colorways': ['light_garment', 'dark_garment'],
        'print_methods': ['DTG', 'DTF'],
        'gate_status': {},
    }


def _seed(tmp_path: Path) -> Database:
    database = Database(tmp_path / 'forja.sqlite3')
    apparel = ApparelRepository(database)
    artifacts = ArtifactStore(database, tmp_path / 'artifacts')
    apparel.register_project('studio', 'Studio')
    apparel.register_collection('studio', 'SKY', 'Sky Atlas')
    apparel.register_collection('studio', 'SEA', 'Sea Atlas')

    source_v1 = tmp_path / 'source-v1.png'
    source_v1.write_bytes(b'review-source-v1')
    artifact_v1 = artifacts.put_file(source_v1, kind='input')
    spec_v1 = ApparelDesignSpec.from_dict(
        _spec(artifact_v1.digest, collection_id='SKY', design_id='SKY-002')
    )
    apparel.save_design(spec_v1)
    apparel.record_approval(
        project_id='studio',
        design_id='SKY-002',
        design_version=1,
        gate_name='commercial_rights',
        decision='approved',
        actor_id='service:legal',
        actor_type='service',
        artifact_digest=artifact_v1.digest,
        comment='Previous revision only',
    )

    source_v2 = tmp_path / 'source-v2.png'
    source_v2.write_bytes(b'review-source-v2')
    artifact_v2 = artifacts.put_file(source_v2, kind='input')
    snapshot_sha256 = '9' * 64
    review_bundle_sha256 = '8' * 64
    snapshot = {
        'source': {'franchise': 'Sky Atlas'},
        'revision': {
            'id': 'rev-2',
            'ordinal': 2,
            'source_blob_sha256': artifact_v2.digest,
            'review_bundle_sha256': review_bundle_sha256,
        },
    }
    with database.transaction() as connection:
        connection.execute(
            'INSERT INTO archive_import_snapshots('
            'snapshot_sha256, schema_name, source_system, source_project_id, '
            'source_design_id, source_revision_id, source_revision_ordinal, '
            'source_blob_sha256, source_label, source_snapshot_path, snapshot_json, '
            'imported_iso) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (
                snapshot_sha256,
                'archive-creative-os/forja-snapshot/1',
                'StudioArchive',
                'studio',
                'SKY-002',
                'rev-2',
                2,
                artifact_v2.digest,
                'fixture',
                'fixture.json',
                json.dumps(snapshot),
                '2026-08-10T00:00:00+00:00',
            ),
        )
        connection.execute(
            'INSERT INTO archive_import_records('
            'snapshot_sha256, record_kind, external_id, canonical_id, '
            'authority_scope, evidence_artifact_digest, payload_json'
            ") VALUES (?, 'technical_verification', ?, ?, 'audit_only', NULL, '{}')",
            (snapshot_sha256, 'technical-2', 'technical-2'),
        )
    promotion_spec = _spec(
        artifact_v2.digest,
        collection_id='SKY',
        design_id='SKY-002',
        version=2,
        name='Review design revised',
    )
    promotion_spec.update(
        {'source_snapshot_sha256': snapshot_sha256, 'source_revision_id': 'rev-2'}
    )
    apply_apparel_promotion(
        database,
        snapshot_sha256=snapshot_sha256,
        spec=promotion_spec,
        promotion_id='promotion-sky-002-v2',
    )
    invalidate_apparel_decisions(
        database,
        project_id='studio',
        design_id='SKY-002',
        design_version=2,
        previous_artifact_sha256=artifact_v1.digest,
        current_artifact_sha256=artifact_v2.digest,
        reason='new source revision',
    )

    failed_source = tmp_path / 'failed.png'
    failed_source.write_bytes(b'failed-source')
    failed_artifact = artifacts.put_file(failed_source, kind='input')
    failed_spec = ApparelDesignSpec.from_dict(
        _spec(failed_artifact.digest, collection_id='SEA', design_id='SEA-004')
    )
    apparel.save_design(failed_spec)
    engine = PipelineEngine(
        PipelineRepository(database),
        default_operator_registry(),
        artifacts,
        tmp_path / 'workspaces',
    )
    failed_run, _ = engine.create_run(
        apparel_v1_recipe(),
        {'apparel_spec': failed_spec.to_dict()},
        force=True,
    )
    engine.repository.set_run_status(
        str(failed_run['run_id']),
        'failed',
        error={'code': 'provider_timeout', 'message': 'provider did not answer'},
    )

    external_source = tmp_path / 'external.png'
    external_source.write_bytes(b'external-gate-source')
    external_artifact = artifacts.put_file(external_source, kind='input')
    external_spec = ApparelDesignSpec.from_dict(
        _spec(external_artifact.digest, collection_id='SKY', design_id='SKY-003')
    )
    apparel.save_design(external_spec)
    external_run, _ = engine.create_run(
        apparel_v1_recipe(),
        {'apparel_spec': external_spec.to_dict()},
        force=True,
    )
    engine.repository.set_run_status(
        str(external_run['run_id']),
        'blocked',
        error={
            'code': 'missing_gates',
            'gates': ['commercial_rights', 'supplier_specification', 'physical_sample'],
        },
    )
    return database


def test_review_inbox_projects_lineage_differences_and_is_audit_only(
    tmp_path: Path,
) -> None:
    result = review_inbox(
        _seed(tmp_path),
        collection='SKY',
        franchise='Sky Atlas',
        status='review_pending',
        revision='rev-2',
    )

    assert result['schema'] == 'forja-review-inbox/1'
    assert result['authority_scope'] == 'audit_only'
    assert result['can_satisfy_human_gate'] is False
    assert result['total'] == 1
    item = result['items'][0]
    assert item['design_id'] == 'SKY-002'
    assert item['technical_status'] == 'pass'
    assert item['current_revision']['design_version'] == 2
    assert item['current_revision']['source_revision_id'] == 'rev-2'
    assert item['current_revision']['review_bundle_sha256'] == '8' * 64
    assert item['previous_revision']['design_version'] == 1
    assert item['previous_revision']['source_revision_id'] is None
    assert item['previous_revision']['review_bundle_sha256'] is None
    assert item['differences']['source_changed'] is True
    assert 'approved_source_sha256' in item['differences']['changed_fields']
    assert item['decisions'] == []
    assert item['previous_decisions'][0]['gate_name'] == 'commercial_rights'
    assert len(item['invalidations']) == 3
    assert item['release_ready'] is False
    assert item['pipeline'] is None

    historical_root = tmp_path / 'historical'
    historical_root.mkdir()
    historical = review_inbox(_seed(historical_root), revision='1')
    assert historical['total'] == 3
    assert {entry['design_id'] for entry in historical['items']} == {
        'SKY-002',
        'SKY-003',
        'SEA-004',
    }


def test_review_inbox_filters_failures_without_treating_gate_blocks_as_failures(
    tmp_path: Path,
) -> None:
    database = _seed(tmp_path)
    result = review_inbox(database, failure='provider_timeout')
    external = review_inbox(database, status='blocked_external')

    assert result['total'] == 1
    assert result['items'][0]['design_id'] == 'SEA-004'
    assert result['items'][0]['status'] == 'failed'
    assert result['items'][0]['failure'] == {
        'code': 'provider_timeout',
        'message': 'provider did not answer',
    }
    assert result['items'][0]['pipeline']['lease_history'] == []
    assert result['items'][0]['pipeline']['provider_history'] == []
    assert result['items'][0]['pipeline']['generation_history'] == []
    assert result['items'][0]['pipeline']['generation_event_history'] == []
    assert result['items'][0]['pipeline']['gpu_lease_history'] == []
    assert external['total'] == 1
    assert external['items'][0]['design_id'] == 'SKY-003'
    assert external['items'][0]['failure'] is None
    assert external['items'][0]['pipeline_missing_gates'] == [
        'commercial_rights',
        'supplier_specification',
        'physical_sample',
    ]


def test_review_inbox_endpoint_is_get_only_and_preserves_authority(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    database = _seed(tmp_path)
    monkeypatch.setattr(apparel_router, 'runtime', PipelineRuntime(database))

    response = client.get(
        '/api/v1/atelier/review-inbox'
        '?collection=SKY&franchise=Sky%20Atlas&status=review_pending&revision=2'
    )
    method_not_allowed = client.post('/api/v1/atelier/review-inbox', json={})

    assert response.status_code == 200
    assert response.json()['total'] == 1
    assert response.json()['can_satisfy_human_gate'] is False
    assert method_not_allowed.status_code == 405
