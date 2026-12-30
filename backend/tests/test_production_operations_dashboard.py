"""Read-only production aggregates for the operations dashboard."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.application.design_batches import design_candidate_recipe
from app.application.pipelines.operators import synthetic_recipe
from app.application.pipelines.runtime import PipelineRuntime
from app.domain.apparel import ApparelDesignSpec
from app.persistence.apparel_repository import ApparelRepository
from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from app.services.diagnostics import metrics


def _spec(source_sha256: str, *, version: int) -> dict[str, Any]:
    return {
        'project_id': 'studio',
        'collection_id': 'SKY',
        'design_id': 'SKY-OPS',
        'version': version,
        'name': f'Operations fixture v{version}',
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


def _counts(database: Database) -> dict[str, int]:
    tables = (
        'apparel_designs',
        'apparel_approvals',
        'apparel_commercial_releases',
        'pipeline_runs',
        'pipeline_events',
        'generation_jobs',
        'generation_job_events',
    )
    with database.connect() as connection:
        return {
            table: int(connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0])
            for table in tables
        }


def test_production_dashboard_aggregates_exact_state_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    monkeypatch.setenv('FORJA_ARTIFACTS_DIR', str(tmp_path / 'artifacts'))
    monkeypatch.setenv('FORJA_WORKSPACES_DIR', str(tmp_path / 'workspaces'))
    runtime = PipelineRuntime(database)
    runtime.initialize()
    apparel = ApparelRepository(database)
    artifacts = ArtifactStore(database, tmp_path / 'artifacts')
    apparel.register_project('studio', 'Studio')
    apparel.register_collection('studio', 'SKY', 'Sky Atlas')

    source = tmp_path / 'source.png'
    source.write_bytes(b'operations-dashboard-source')
    artifact = artifacts.put_file(source, kind='input')
    apparel.save_design(ApparelDesignSpec.from_dict(_spec(artifact.digest, version=1)))
    apparel.save_design(ApparelDesignSpec.from_dict(_spec(artifact.digest, version=2)))
    apparel.record_approval(
        project_id='studio',
        design_id='SKY-OPS',
        design_version=1,
        gate_name='commercial_rights',
        decision='approved',
        actor_id='service:legal',
        actor_type='service',
        artifact_digest=artifact.digest,
    )

    runtime.engine.create_run(
        design_candidate_recipe(),
        {'candidate_index': 1},
        force=True,
    )
    failed, _ = runtime.engine.create_run(synthetic_recipe(), {'value': 'failed'}, force=True)
    runtime.repository.set_run_status(
        str(failed['run_id']),
        'failed',
        error={'code': 'fixture_failure', 'safe_to_retry': False},
    )
    recovered, _ = runtime.engine.create_run(
        synthetic_recipe(), {'value': 'recovered'}, force=True
    )
    recovered_id = str(recovered['run_id'])
    assert runtime.repository.claim_run(recovered_id, 'expired-fixture') is True
    runtime.repository.start_stage(
        recovered_id,
        'echo',
        'core_echo',
        '1',
        {'value': 'recovered'},
        lease_token='expired-fixture',
    )
    with database.transaction() as connection:
        connection.execute(
            'UPDATE pipeline_runs SET lease_expires_iso = ? WHERE run_id = ?',
            ('1970-01-01T00:00:00+00:00', recovered_id),
        )
    assert runtime.repository.recover_orphans() == [recovered_id]

    before = _counts(database)
    payload = metrics(runtime)
    after = _counts(database)
    production = payload['production']

    assert after == before
    assert production['authority_scope'] == 'audit_only'
    assert production['can_satisfy_human_gate'] is False
    assert production['designs'] == {'identities': 1, 'versions': 2, 'collections': 1}
    assert production['candidates'] == {'runs': 1, 'active': 1, 'failed': 0}
    assert production['failures'] == {
        'durable_records': 1,
        'pipeline_runs': 1,
        'generation_jobs': 0,
        'provider_executions': 0,
    }
    assert production['reviews'] == {
        'pending': 1,
        'approval_decisions': 1,
        'verified_human_approved_decisions': 0,
    }
    assert production['release'] == {
        'blocked_latest_designs': 1,
        'authorized_latest_designs': 0,
        'records': 0,
    }
    assert production['recoveries'] == {
        'events': 1,
        'pipeline_runs': 1,
        'generation_jobs': 0,
    }

    challenge = apparel.create_human_challenge(
        project_id='studio',
        design_id='SKY-OPS',
        design_version=2,
        gate_name='reviewer_art_approved',
        decision='approved',
        artifact_digest=artifact.digest,
        comment='Verified dashboard fixture',
        pipeline_run_id=None,
        transport_actor_id='service:test',
    )
    apparel.record_approval(
        project_id='studio',
        design_id='SKY-OPS',
        design_version=2,
        gate_name='reviewer_art_approved',
        decision='approved',
        actor_id='human:reviewer-fixture',
        actor_type='human',
        artifact_digest=artifact.digest,
        decision_id='approval_dashboard_fixture',
        comment='Verified dashboard fixture',
        assurance_level='verified',
        authentication_method='local_relay_approval',
        attestation_provider='local_relay',
        attestation_id='approval_dashboard_fixture',
        human_challenge_id=str(challenge['challenge_id']),
        relay_run_id='relay_dashboard_fixture',
    )

    before_verified_read = _counts(database)
    verified_reviews = metrics(runtime)['production']['reviews']
    assert _counts(database) == before_verified_read
    assert verified_reviews == {
        'pending': 1,
        'approval_decisions': 2,
        'verified_human_approved_decisions': 1,
    }
