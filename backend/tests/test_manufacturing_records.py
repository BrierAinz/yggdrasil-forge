from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.apparel import ApparelConflictError, ApparelDesignSpec, ApparelValidationError
from app.domain.manufacturing import ManufacturingSpecification, PhysicalSampleRecord
from app.persistence.apparel_repository import ApparelRepository
from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from app.persistence.manufacturing_repository import ManufacturingRepository
from app.persistence.paths import database_path


def _prepare(database: Database, root: Path) -> tuple[ApparelRepository, str]:
    apparel = ApparelRepository(database)
    apparel.register_project('studio', 'PROMETEO × Brier Goods')
    apparel.register_collection('studio', 'ANI-SKY-01', 'Sky Atlas')
    evidence = root / 'supplier-specification.txt'
    evidence.write_text('DTG supplier specification v1', encoding='utf-8')
    artifact = ArtifactStore(database, root / 'artifacts').put_file(evidence, kind='input')
    apparel.save_design(
        ApparelDesignSpec.from_dict(
            {
                'project_id': 'studio',
                'collection_id': 'ANI-SKY-01',
                'design_id': 'SKY-002',
                'version': 1,
                'name': 'GOLDEN VERTICAL',
                'approved_source_sha256': artifact.digest,
                'canvas': {
                    'width_px': 100,
                    'height_px': 100,
                    'dpi': 100,
                    'maximum_dimension_cm': 2.54,
                    'artwork_maximum_cm': 2.0,
                },
                'colorways': ['black'],
                'print_methods': ['DTG'],
                'gate_status': {},
            }
        )
    )
    return apparel, artifact.digest


def _specification(artifact_digest: str, **overrides: Any) -> ManufacturingSpecification:
    payload: dict[str, Any] = {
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
            'width_cm': 32.0,
            'height_cm': 40.0,
        },
        'ink_profile': 'DTG-CMYKW-v3',
        'required_dpi': 300,
        'evidence_artifact_digest': artifact_digest,
        'notes': 'White underbase; api_key=must-not-persist',
    }
    payload.update(overrides)
    return ManufacturingSpecification.from_dict(payload)


def _put_artifact(database: Database, root: Path, name: str, payload: bytes) -> str:
    path = root / name
    path.write_bytes(payload)
    return ArtifactStore(database, root / 'artifacts').put_file(path, kind='input').digest


def _sample(
    specification_id: str,
    evidence_digest: str,
    photo_digest: str,
    **overrides: Any,
) -> PhysicalSampleRecord:
    payload: dict[str, Any] = {
        'project_id': 'studio',
        'design_id': 'SKY-002',
        'design_version': 1,
        'specification_id': specification_id,
        'sample_date': '2026-08-11',
        'outcome': 'pass',
        'issue_classification': 'none',
        'issues': [],
        'evidence_artifact_digest': evidence_digest,
        'photo_artifact_digests': [photo_digest],
        'notes': 'Physical sample inspected locally',
    }
    payload.update(overrides)
    return PhysicalSampleRecord.from_dict(payload)


def test_schema_15_upgrades_to_16_without_rewriting_designs(tmp_path: Path) -> None:
    source = Path(__file__).parents[1] / 'app' / 'persistence' / 'migrations'
    migrations = tmp_path / 'migrations'
    migrations.mkdir()
    for migration in sorted(source.glob('*.sql')):
        if int(migration.stem.split('_', 1)[0]) <= 15:
            (migrations / migration.name).write_bytes(migration.read_bytes())
    database = Database(tmp_path / 'forja.sqlite3')
    database.migrations_dir = migrations
    assert database.migrate().current_version == 15
    apparel = ApparelRepository(database)
    apparel.register_project('studio', 'PROMETEO × Brier Goods')
    apparel.register_collection('studio', 'ANI-SKY-01', 'Sky Atlas')
    spec = ApparelDesignSpec.from_dict(
        {
            'project_id': 'studio',
            'collection_id': 'ANI-SKY-01',
            'design_id': 'SKY-002',
            'version': 1,
            'name': 'GOLDEN VERTICAL',
            'approved_source_sha256': 'a' * 64,
            'canvas': {
                'width_px': 100,
                'height_px': 100,
                'dpi': 100,
                'maximum_dimension_cm': 2.54,
                'artwork_maximum_cm': 2.0,
            },
            'colorways': ['black'],
            'print_methods': ['DTG'],
            'gate_status': {},
        }
    )
    apparel.save_design(spec)

    migration_16 = source / '0016_manufacturing_records.sql'
    (migrations / migration_16.name).write_bytes(migration_16.read_bytes())
    report = database.migrate()

    assert report.previous_version == 15
    assert report.current_version == 16
    assert report.applied == ('0016_manufacturing_records.sql',)
    assert report.backup_path is not None and report.backup_path.is_file()
    assert apparel.get_design('studio', 'SKY-002', 1).fingerprint == spec.fingerprint
    with database.connect() as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        checksum = connection.execute(
            'SELECT sha256 FROM schema_migrations WHERE version = 16'
        ).fetchone()
    assert {'apparel_suppliers', 'apparel_manufacturing_specifications'} <= tables
    assert checksum is not None and len(str(checksum[0])) == 64


def test_schema_16_upgrades_to_17_without_rewriting_manufacturing(
    tmp_path: Path,
) -> None:
    source = Path(__file__).parents[1] / 'app' / 'persistence' / 'migrations'
    migrations = tmp_path / 'migrations'
    migrations.mkdir()
    for migration in sorted(source.glob('*.sql')):
        if int(migration.stem.split('_', 1)[0]) <= 16:
            (migrations / migration.name).write_bytes(migration.read_bytes())
    database = Database(tmp_path / 'forja.sqlite3')
    database.migrations_dir = migrations
    assert database.migrate().current_version == 16
    _, artifact_digest = _prepare(database, tmp_path)
    manufacturing = ManufacturingRepository(database)
    manufacturing.register_supplier(
        supplier_id='supplier-mx-01',
        name='Playeras del Centro',
        metadata={},
        recorded_by='service:operator',
    )
    created = manufacturing.record_specification(
        _specification(artifact_digest), recorded_by='service:operator'
    )

    migration_17 = source / '0017_physical_sample_records.sql'
    (migrations / migration_17.name).write_bytes(migration_17.read_bytes())
    report = database.migrate()

    assert report.previous_version == 16
    assert report.current_version == 17
    assert report.applied == ('0017_physical_sample_records.sql',)
    assert report.backup_path is not None and report.backup_path.is_file()
    specifications = manufacturing.list_specifications(
        project_id='studio', design_id='SKY-002', design_version=1
    )
    assert specifications[0]['specification_id'] == created['specification_id']
    with database.connect() as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        checksum = connection.execute(
            'SELECT sha256 FROM schema_migrations WHERE version = 17'
        ).fetchone()
    assert {'apparel_physical_samples', 'apparel_physical_sample_photos'} <= tables
    assert checksum is not None and len(str(checksum[0])) == 64


def test_manufacturing_records_are_append_only_and_gate_neutral(tmp_path: Path) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    apparel, artifact_digest = _prepare(database, tmp_path)
    repository = ManufacturingRepository(database)
    baseline_design = apparel.get_design('studio', 'SKY-002', 1).to_dict()
    baseline_readiness = apparel.readiness('studio', 'SKY-002', 1)

    supplier = repository.register_supplier(
        supplier_id='supplier-mx-01',
        name='Playeras del Centro',
        metadata={'region': 'MX', 'api_key': 'must-not-persist'},
        recorded_by='service:operator',
    )
    replayed_supplier = repository.register_supplier(
        supplier_id='supplier-mx-01',
        name='Playeras del Centro',
        metadata={'region': 'MX', 'api_key': 'another-secret'},
        recorded_by='service:operator',
    )
    assert supplier['idempotent_replay'] is False
    assert replayed_supplier['idempotent_replay'] is True
    assert 'must-not-persist' not in str(supplier)
    with pytest.raises(ApparelConflictError, match='append-only'):
        repository.register_supplier(
            supplier_id='supplier-mx-01',
            name='Different supplier',
            metadata={},
            recorded_by='service:operator',
        )

    with pytest.raises(ApparelConflictError, match='matching manufacturing evidence'):
        apparel.record_approval(
            project_id='studio',
            design_id='SKY-002',
            design_version=1,
            gate_name='supplier_specification',
            decision='approved',
            actor_id='service:operator',
            actor_type='service',
            artifact_digest=artifact_digest,
        )

    created = repository.record_specification(
        _specification(artifact_digest),
        recorded_by='service:operator',
    )
    replayed = repository.record_specification(
        _specification(artifact_digest),
        recorded_by='service:operator',
    )

    assert replayed['specification_id'] == created['specification_id']
    assert replayed['idempotent_replay'] is True
    assert created['authority_scope'] == 'operational_record_only'
    assert created['can_satisfy_supplier_gate'] is False
    assert created['can_satisfy_physical_sample_gate'] is False
    assert created['art_master_mutated'] is False
    assert created['art_master_sha256'] == artifact_digest
    assert 'must-not-persist' not in str(created)
    assert apparel.get_design('studio', 'SKY-002', 1).to_dict() == baseline_design
    assert apparel.readiness('studio', 'SKY-002', 1) == baseline_readiness
    assert 'supplier_specification' in baseline_readiness['missing_gates']

    apparel.record_approval(
        project_id='studio',
        design_id='SKY-002',
        design_version=1,
        gate_name='supplier_specification',
        decision='approved',
        actor_id='service:operator',
        actor_type='service',
        artifact_digest=artifact_digest,
    )
    approved_readiness = apparel.readiness('studio', 'SKY-002', 1)
    assert approved_readiness['gate_status']['supplier_specification'] is True
    assert approved_readiness['release_ready'] is False

    with database.transaction() as connection:
        with pytest.raises(sqlite3.IntegrityError, match='append-only'):
            connection.execute(
                'UPDATE apparel_manufacturing_specifications SET garment_color = ?',
                ('white',),
            )
    with database.transaction() as connection:
        with pytest.raises(sqlite3.IntegrityError, match='append-only'):
            connection.execute('DELETE FROM apparel_suppliers')


def test_manufacturing_http_records_and_reads_without_approval(
    client: TestClient,
    tmp_path: Path,
) -> None:
    database = Database(database_path())
    apparel, artifact_digest = _prepare(database, tmp_path)

    supplier = client.post(
        '/api/v1/atelier/suppliers',
        json={
            'supplier_id': 'supplier-mx-01',
            'name': 'Playeras del Centro',
            'metadata': {'region': 'MX'},
        },
    )
    assert supplier.status_code == 201, supplier.text
    body = _specification(artifact_digest).to_dict()
    created = client.post('/api/v1/atelier/manufacturing/specifications', json=body)
    assert created.status_code == 201, created.text
    record = created.json()
    assert record['supplier_name'] == 'Playeras del Centro'
    assert record['print_area']['placement'] == 'front-center'
    assert record['can_satisfy_supplier_gate'] is False
    assert record['art_master_mutated'] is False

    listed = client.get(
        '/api/v1/atelier/designs/studio/SKY-002/manufacturing-specifications',
        params={'version': 1},
    )
    assert listed.status_code == 200
    assert [item['specification_id'] for item in listed.json()] == [
        record['specification_id']
    ]
    readiness = apparel.readiness('studio', 'SKY-002', 1)
    assert readiness['gate_status'].get('supplier_specification') is not True
    assert readiness['release_ready'] is False

    rejected_evidence = _put_artifact(
        database, tmp_path, 'api-rejected-sample.txt', b'rejected sample report'
    )
    rejected_photo = _put_artifact(
        database, tmp_path, 'api-rejected-sample.jpg', b'rejected photo'
    )
    rejected_body = _sample(
        record['specification_id'],
        rejected_evidence,
        rejected_photo,
        outcome='rejected',
        issue_classification='supplier_calibration',
        issues=['ink curing failed'],
    ).to_dict()
    rejected = client.post(
        '/api/v1/atelier/manufacturing/physical-samples', json=rejected_body
    )
    assert rejected.status_code == 201, rejected.text
    assert rejected.json()['art_decision_effect'] == 'none'
    rejected_approval = client.post(
        '/api/v1/atelier/approvals',
        json={
            'project_id': 'studio',
            'design_id': 'SKY-002',
            'design_version': 1,
            'gate_name': 'physical_sample',
            'decision': 'approved',
            'artifact_digest': rejected_evidence,
        },
    )
    assert rejected_approval.status_code == 409
    explicit_rejection = client.post(
        '/api/v1/atelier/approvals',
        json={
            'project_id': 'studio',
            'design_id': 'SKY-002',
            'design_version': 1,
            'gate_name': 'physical_sample',
            'decision': 'rejected',
            'artifact_digest': rejected_evidence,
        },
    )
    assert explicit_rejection.status_code == 201, explicit_rejection.text
    assert explicit_rejection.json()['evidence']['operational_evidence'][
        'sample_outcome'
    ] == 'rejected'
    rejected_readiness = apparel.readiness('studio', 'SKY-002', 1)
    assert rejected_readiness['gate_status']['physical_sample'] is False
    assert rejected_readiness['gate_status'].get('reviewer_art_approved') is not True

    passing_evidence = _put_artifact(
        database, tmp_path, 'api-passing-sample.txt', b'passing sample report'
    )
    passing_photo = _put_artifact(
        database, tmp_path, 'api-passing-sample.jpg', b'passing photo'
    )
    passing_body = _sample(
        record['specification_id'], passing_evidence, passing_photo
    ).to_dict()
    passing = client.post(
        '/api/v1/atelier/manufacturing/physical-samples', json=passing_body
    )
    assert passing.status_code == 201, passing.text
    samples = client.get(
        '/api/v1/atelier/designs/studio/SKY-002/physical-samples',
        params={'version': 1},
    )
    assert samples.status_code == 200
    assert {item['outcome'] for item in samples.json()} == {'pass', 'rejected'}

    supplier_approval = client.post(
        '/api/v1/atelier/approvals',
        json={
            'project_id': 'studio',
            'design_id': 'SKY-002',
            'design_version': 1,
            'gate_name': 'supplier_specification',
            'decision': 'approved',
            'artifact_digest': artifact_digest,
        },
    )
    assert supplier_approval.status_code == 201, supplier_approval.text
    assert supplier_approval.json()['evidence']['operational_evidence']['kind'] == (
        'manufacturing_specification'
    )
    physical_approval = client.post(
        '/api/v1/atelier/approvals',
        json={
            'project_id': 'studio',
            'design_id': 'SKY-002',
            'design_version': 1,
            'gate_name': 'physical_sample',
            'decision': 'approved',
            'artifact_digest': passing_evidence,
        },
    )
    assert physical_approval.status_code == 201, physical_approval.text
    final_readiness = apparel.readiness('studio', 'SKY-002', 1)
    assert final_readiness['gate_status']['supplier_specification'] is True
    assert final_readiness['gate_status']['physical_sample'] is True
    assert final_readiness['gate_status'].get('reviewer_art_approved') is not True
    assert final_readiness['release_ready'] is False

    missing = dict(body)
    missing['evidence_artifact_digest'] = 'f' * 64
    response = client.post('/api/v1/atelier/manufacturing/specifications', json=missing)
    assert response.status_code == 404

    unsafe = dict(body)
    unsafe['physical_sample'] = 'pass'
    response = client.post('/api/v1/atelier/manufacturing/specifications', json=unsafe)
    assert response.status_code == 422


def test_physical_sample_requires_explicit_pass_evidence_and_never_rejects_art(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    apparel, specification_digest = _prepare(database, tmp_path)
    repository = ManufacturingRepository(database)
    repository.register_supplier(
        supplier_id='supplier-mx-01',
        name='Playeras del Centro',
        metadata={},
        recorded_by='service:operator',
    )
    specification = repository.record_specification(
        _specification(specification_digest),
        recorded_by='service:operator',
    )
    sample_evidence = _put_artifact(
        database, tmp_path, 'sample-report.txt', b'physical sample report'
    )
    photo = _put_artifact(database, tmp_path, 'sample-front.jpg', b'photo bytes')

    with pytest.raises(ApparelValidationError, match='passing sample'):
        _sample(
            specification['specification_id'],
            sample_evidence,
            photo,
            issues=['unexpected issue'],
        )
    rejected = repository.record_physical_sample(
        _sample(
            specification['specification_id'],
            sample_evidence,
            photo,
            outcome='rejected',
            issue_classification='supplier_calibration',
            issues=['white underbase is under-cured'],
        ),
        recorded_by='service:operator',
    )
    replayed = repository.record_physical_sample(
        _sample(
            specification['specification_id'],
            sample_evidence,
            photo,
            outcome='rejected',
            issue_classification='supplier_calibration',
            issues=['white underbase is under-cured'],
        ),
        recorded_by='service:operator',
    )
    assert replayed['sample_id'] == rejected['sample_id']
    assert replayed['idempotent_replay'] is True
    assert rejected['eligible_for_physical_sample_decision'] is False
    assert rejected['art_decision_effect'] == 'none'
    assert rejected['issue_classification'] == 'supplier_calibration'
    assert apparel.readiness('studio', 'SKY-002', 1)['gate_status'] == {}
    with pytest.raises(ApparelConflictError, match='PASS sample evidence'):
        apparel.record_approval(
            project_id='studio',
            design_id='SKY-002',
            design_version=1,
            gate_name='physical_sample',
            decision='approved',
            actor_id='service:operator',
            actor_type='service',
            artifact_digest=sample_evidence,
        )
    apparel.record_approval(
        project_id='studio',
        design_id='SKY-002',
        design_version=1,
        gate_name='physical_sample',
        decision='rejected',
        actor_id='service:operator',
        actor_type='service',
        artifact_digest=sample_evidence,
    )
    rejected_readiness = apparel.readiness('studio', 'SKY-002', 1)
    assert rejected_readiness['gate_status']['physical_sample'] is False
    assert rejected_readiness['gate_status'].get('reviewer_art_approved') is not True

    passing_evidence = _put_artifact(
        database, tmp_path, 'sample-pass.txt', b'passing physical sample report'
    )
    passing_photo = _put_artifact(database, tmp_path, 'sample-pass.jpg', b'pass photo')
    passing = repository.record_physical_sample(
        _sample(
            specification['specification_id'],
            passing_evidence,
            passing_photo,
        ),
        recorded_by='service:operator',
    )
    assert passing['eligible_for_physical_sample_decision'] is True
    evidence = repository.validate_gate_evidence(
        project_id='studio',
        design_id='SKY-002',
        design_version=1,
        gate_name='physical_sample',
        decision='approved',
        artifact_digest=passing_evidence,
    )
    assert evidence is not None and evidence['record_id'] == passing['sample_id']

    apparel.record_approval(
        project_id='studio',
        design_id='SKY-002',
        design_version=1,
        gate_name='physical_sample',
        decision='approved',
        actor_id='service:operator',
        actor_type='service',
        artifact_digest=passing_evidence,
    )
    readiness = apparel.readiness('studio', 'SKY-002', 1)
    assert readiness['gate_status']['physical_sample'] is True
    assert readiness['gate_status'].get('reviewer_art_approved') is not True
    assert readiness['release_ready'] is False
    with database.transaction() as connection:
        with pytest.raises(sqlite3.IntegrityError, match='append-only'):
            connection.execute(
                "UPDATE apparel_physical_samples SET outcome = 'rejected'"
            )
