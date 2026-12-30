from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.domain.apparel import ApparelConflictError, ApparelDesignSpec
from app.domain.commercial_release import CommercialReleaseRequest
from app.domain.manufacturing import ManufacturingSpecification, PhysicalSampleRecord
from app.persistence.apparel_repository import ApparelRepository
from app.persistence.artifacts import ArtifactStore
from app.persistence.commercial_release_repository import CommercialReleaseRepository
from app.persistence.database import Database
from app.persistence.manufacturing_repository import ManufacturingRepository
from app.persistence.paths import database_path


def _put(database: Database, root: Path, name: str, payload: bytes) -> str:
    path = root / name
    path.write_bytes(payload)
    return ArtifactStore(database, root / 'artifacts').put_file(path, kind='output').digest


def _human_approval(
    repository: ApparelRepository,
    *,
    gate_name: str,
    artifact_digest: str,
    ordinal: int,
) -> dict[str, object]:
    challenge = repository.create_human_challenge(
        project_id='studio',
        design_id='SKY-002',
        design_version=1,
        gate_name=gate_name,
        decision='approved',
        artifact_digest=artifact_digest,
        comment='Isolated commercial release fixture',
        pipeline_run_id=None,
        transport_actor_id='service:test',
    )
    relay_approval_id = f'approval_fixture_{ordinal}'
    return repository.record_approval(
        project_id='studio',
        design_id='SKY-002',
        design_version=1,
        gate_name=gate_name,
        decision='approved',
        actor_id='human:reviewer-fixture',
        actor_type='human',
        artifact_digest=artifact_digest,
        decision_id=relay_approval_id,
        comment='Isolated commercial release fixture',
        assurance_level='verified',
        authentication_method='local_relay_approval',
        attestation_provider='local_relay',
        attestation_id=relay_approval_id,
        human_challenge_id=str(challenge['challenge_id']),
        relay_run_id='relay_fixture_release',
    )


def _fixture(
    database: Database, root: Path
) -> tuple[
    ApparelRepository,
    CommercialReleaseRepository,
    CommercialReleaseRequest,
    dict[str, str],
]:
    apparel = ApparelRepository(database)
    apparel.register_project('studio', 'PROMETEO x Brier Goods')
    apparel.register_collection('studio', 'ANI-SKY-01', 'Sky Atlas')
    digests = {
        'art': _put(database, root, 'art-master.png', b'art master'),
        'technical': _put(database, root, 'technical-package.zip', b'technical package'),
        'rights': _put(database, root, 'rights.pdf', b'commercial rights'),
        'specification': _put(database, root, 'supplier-spec.pdf', b'supplier spec'),
        'sample': _put(database, root, 'sample-report.pdf', b'PASS sample report'),
        'photo': _put(database, root, 'sample-front.jpg', b'front sample photo'),
        'release': _put(database, root, 'release-package.zip', b'release package'),
    }
    apparel.save_design(
        ApparelDesignSpec.from_dict(
            {
                'project_id': 'studio',
                'collection_id': 'ANI-SKY-01',
                'design_id': 'SKY-002',
                'version': 1,
                'name': 'GOLDEN VERTICAL',
                'approved_source_sha256': digests['art'],
                'canvas': {
                    'width_px': 4000,
                    'height_px': 5000,
                    'dpi': 300,
                    'maximum_dimension_cm': 42.33,
                    'artwork_maximum_cm': 40.0,
                },
                'colorways': ['black'],
                'print_methods': ['DTG'],
                'gate_status': {},
            }
        )
    )
    manufacturing = ManufacturingRepository(database)
    manufacturing.register_supplier(
        supplier_id='supplier-mx-01',
        name='Playeras del Centro',
        metadata={'region': 'MX'},
        recorded_by='service:test',
    )
    specification = manufacturing.record_specification(
        ManufacturingSpecification.from_dict(
            {
                'project_id': 'studio',
                'design_id': 'SKY-002',
                'design_version': 1,
                'supplier_id': 'supplier-mx-01',
                'garment_model': 'Heavy Tee 240',
                'fabric': '100% cotton 240 gsm',
                'garment_color': 'black',
                'printing_process': 'DTG',
                'print_area': {
                    'placement': 'front-center',
                    'width_cm': 32,
                    'height_cm': 40,
                },
                'ink_profile': 'DTG-CMYKW-v3',
                'required_dpi': 300,
                'evidence_artifact_digest': digests['specification'],
            }
        ),
        recorded_by='service:test',
    )
    sample = manufacturing.record_physical_sample(
        PhysicalSampleRecord.from_dict(
            {
                'project_id': 'studio',
                'design_id': 'SKY-002',
                'design_version': 1,
                'specification_id': specification['specification_id'],
                'sample_date': '2026-08-11',
                'outcome': 'pass',
                'issue_classification': 'none',
                'issues': [],
                'evidence_artifact_digest': digests['sample'],
                'photo_artifact_digests': [digests['photo']],
            }
        ),
        recorded_by='service:test',
    )
    release = CommercialReleaseRequest.from_dict(
        {
            'project_id': 'studio',
            'design_id': 'SKY-002',
            'design_version': 1,
            'supplier_id': 'supplier-mx-01',
            'specification_id': specification['specification_id'],
            'sample_id': sample['sample_id'],
            'artifacts': [
                {
                    'role': 'production_package',
                    'artifact_digest': digests['release'],
                },
                {
                    'role': 'technical_package',
                    'artifact_digest': digests['technical'],
                },
            ],
            'notes': 'Local authorization only',
        }
    )
    return apparel, CommercialReleaseRepository(database), release, digests


def _approve_all(apparel: ApparelRepository, digests: dict[str, str]) -> None:
    _human_approval(
        apparel,
        gate_name='reviewer_art_approved',
        artifact_digest=digests['art'],
        ordinal=1,
    )
    _human_approval(
        apparel,
        gate_name='reviewer_technical_approved',
        artifact_digest=digests['technical'],
        ordinal=2,
    )
    for gate, digest in (
        ('commercial_rights', digests['rights']),
        ('supplier_specification', digests['specification']),
        ('physical_sample', digests['sample']),
    ):
        operational_evidence = ManufacturingRepository(
            apparel.database
        ).validate_gate_evidence(
            project_id='studio',
            design_id='SKY-002',
            design_version=1,
            gate_name=gate,
            decision='approved',
            artifact_digest=digest,
        )
        apparel.record_approval(
            project_id='studio',
            design_id='SKY-002',
            design_version=1,
            gate_name=gate,
            decision='approved',
            actor_id='service:test',
            actor_type='service',
            artifact_digest=digest,
            evidence={'operational_evidence': operational_evidence}
            if operational_evidence is not None
            else {},
        )


def test_release_requires_all_current_gates_and_is_append_only(tmp_path: Path) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    apparel, repository, request, digests = _fixture(database, tmp_path)

    with pytest.raises(ApparelConflictError, match='blocked by current gates'):
        repository.record_release(request, authority='service:release-operator')

    _approve_all(apparel, digests)
    created = repository.record_release(request, authority='service:release-operator')
    replay_request = CommercialReleaseRequest.from_dict(
        {**request.to_dict(), 'artifacts': list(reversed(request.to_dict()['artifacts']))}
    )
    replayed = repository.record_release(
        replay_request, authority='service:release-operator'
    )

    assert created['commercial_release_authorized'] is True
    assert created['external_publication_performed'] is False
    assert created['append_only'] is True
    assert created['idempotent_replay'] is False
    assert replayed['release_id'] == created['release_id']
    assert replayed['idempotent_replay'] is True
    assert [item['gate_name'] for item in created['decision_lineage']] == [
        'reviewer_art_approved',
        'reviewer_technical_approved',
        'commercial_rights',
        'supplier_specification',
        'physical_sample',
    ]
    assert {item['role'] for item in created['artifacts']} == {
        'production_package',
        'technical_package',
    }

    with database.transaction() as connection:
        with pytest.raises(sqlite3.IntegrityError, match='append-only'):
            connection.execute(
                'UPDATE apparel_commercial_releases SET authority = ?',
                ('service:other',),
            )
    with database.transaction() as connection:
        with pytest.raises(sqlite3.IntegrityError, match='append-only'):
            connection.execute('DELETE FROM apparel_commercial_release_artifacts')

    apparel.record_approval(
        project_id='studio',
        design_id='SKY-002',
        design_version=1,
        gate_name='supplier_specification',
        decision='approved',
        actor_id='service:test',
        actor_type='service',
        artifact_digest=digests['specification'],
        evidence={},
    )
    with pytest.raises(ApparelConflictError, match='selected specification'):
        repository.record_release(request, authority='service:release-operator')

    apparel.record_approval(
        project_id='studio',
        design_id='SKY-002',
        design_version=1,
        gate_name='commercial_rights',
        decision='rejected',
        actor_id='service:test',
        actor_type='service',
        artifact_digest=digests['rights'],
    )
    with pytest.raises(ApparelConflictError, match='commercial_rights'):
        repository.record_release(request, authority='service:release-operator')
    assert repository.list_releases(
        project_id='studio', design_id='SKY-002', design_version=1
    )[0]['release_id'] == created['release_id']


def test_commercial_release_http_is_local_authorization_only(
    client: TestClient, tmp_path: Path
) -> None:
    database = Database(database_path())
    apparel, _, request, digests = _fixture(database, tmp_path)
    _approve_all(apparel, digests)

    created = client.post('/api/v1/atelier/commercial-releases', json=request.to_dict())

    assert created.status_code == 201, created.text
    body = created.json()
    assert body['commercial_release_authorized'] is True
    assert body['external_publication_performed'] is False
    assert body['authority'] == 'local:loopback'
    listed = client.get(
        '/api/v1/atelier/designs/studio/SKY-002/commercial-releases',
        params={'version': 1},
    )
    assert listed.status_code == 200
    assert [item['release_id'] for item in listed.json()] == [body['release_id']]


def test_schema_17_upgrades_to_18_without_rewriting_sample(tmp_path: Path) -> None:
    source = Path(__file__).parents[1] / 'app' / 'persistence' / 'migrations'
    migrations = tmp_path / 'migrations'
    migrations.mkdir()
    for migration in sorted(source.glob('*.sql')):
        if int(migration.stem.split('_', 1)[0]) <= 17:
            (migrations / migration.name).write_bytes(migration.read_bytes())
    database = Database(tmp_path / 'forja.sqlite3')
    database.migrations_dir = migrations
    assert database.migrate().current_version == 17
    _, _, request, _ = _fixture(database, tmp_path)

    migration_18 = source / '0018_commercial_release_records.sql'
    (migrations / migration_18.name).write_bytes(migration_18.read_bytes())
    report = database.migrate()

    assert report.previous_version == 17
    assert report.current_version == 18
    assert report.applied == ('0018_commercial_release_records.sql',)
    assert report.backup_path is not None and report.backup_path.is_file()
    with database.connect() as connection:
        sample = connection.execute(
            'SELECT specification_id FROM apparel_physical_samples WHERE sample_id = ?',
            (request.sample_id,),
        ).fetchone()
        checksum = connection.execute(
            'SELECT sha256 FROM schema_migrations WHERE version = 18'
        ).fetchone()
    assert sample is not None and sample['specification_id'] == request.specification_id
    assert checksum is not None and len(str(checksum[0])) == 64
