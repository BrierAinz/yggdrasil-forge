"""Append-only supplier and manufacturing specification persistence."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.domain.apparel import (
    ApparelConflictError,
    ApparelNotFoundError,
    ApparelValidationError,
)
from app.domain.manufacturing import (
    ManufacturingSpecification,
    PhysicalSampleRecord,
    manufacturing_canonical_sha256,
)
from app.domain.redaction import redact_sensitive
from app.persistence.apparel_repository import ApparelRepository
from app.persistence.database import Database

_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ManufacturingRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    @staticmethod
    def _supplier_row(row: Any, *, idempotent_replay: bool = False) -> dict[str, Any]:
        result = dict(row)
        result['metadata'] = json.loads(str(result.pop('metadata_json')))
        result['idempotent_replay'] = idempotent_replay
        result['authority_scope'] = 'operational_record_only'
        result['can_satisfy_supplier_gate'] = False
        return result

    def register_supplier(
        self,
        *,
        supplier_id: str,
        name: str,
        metadata: dict[str, Any],
        recorded_by: str,
    ) -> dict[str, Any]:
        if _ID.fullmatch(supplier_id) is None:
            raise ApparelValidationError('supplier_id is invalid')
        normalized_name = name.strip()
        if not normalized_name or len(normalized_name) > 200:
            raise ApparelValidationError('supplier name is invalid')
        if not recorded_by.strip():
            raise ApparelValidationError('recorded_by must be non-empty')
        redacted_metadata = redact_sensitive(metadata)
        if not isinstance(redacted_metadata, dict):
            raise ApparelValidationError('supplier metadata must be an object')
        canonical = manufacturing_canonical_sha256(
            {
                'schema': 'forja.supplier/1',
                'supplier_id': supplier_id,
                'name': normalized_name,
                'metadata': redacted_metadata,
                'recorded_by': recorded_by.strip(),
            }
        )
        with self.database.transaction() as connection:
            existing = connection.execute(
                'SELECT * FROM apparel_suppliers WHERE supplier_id = ?',
                (supplier_id,),
            ).fetchone()
            if existing is not None:
                if str(existing['canonical_sha256']) != canonical:
                    raise ApparelConflictError(
                        f'supplier {supplier_id} is append-only and already differs'
                    )
                return self._supplier_row(existing, idempotent_replay=True)
            connection.execute(
                'INSERT INTO apparel_suppliers('
                'supplier_id, canonical_sha256, name, metadata_json, recorded_by, created_iso'
                ') VALUES (?, ?, ?, ?, ?, ?)',
                (
                    supplier_id,
                    canonical,
                    normalized_name,
                    json.dumps(redacted_metadata, ensure_ascii=False, allow_nan=False),
                    recorded_by.strip(),
                    _now(),
                ),
            )
            row = connection.execute(
                'SELECT * FROM apparel_suppliers WHERE supplier_id = ?',
                (supplier_id,),
            ).fetchone()
        if row is None:
            raise RuntimeError('supplier registration did not persist')
        return self._supplier_row(row)

    def list_suppliers(self) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT * FROM apparel_suppliers ORDER BY created_iso, supplier_id'
            ).fetchall()
        return [self._supplier_row(row) for row in rows]

    @staticmethod
    def _specification_row(
        row: Any, *, idempotent_replay: bool = False
    ) -> dict[str, Any]:
        result = dict(row)
        result['print_area'] = json.loads(str(result.pop('print_area_json')))
        result['idempotent_replay'] = idempotent_replay
        result['authority_scope'] = 'operational_record_only'
        result['can_satisfy_supplier_gate'] = False
        result['can_satisfy_physical_sample_gate'] = False
        result['art_master_mutated'] = False
        return result

    def record_specification(
        self,
        specification: ManufacturingSpecification,
        *,
        recorded_by: str,
    ) -> dict[str, Any]:
        if not recorded_by.strip():
            raise ApparelValidationError('recorded_by must be non-empty')
        design = ApparelRepository(self.database).get_design(
            specification.project_id,
            specification.design_id,
            specification.design_version,
        )
        notes = redact_sensitive(specification.notes)
        if notes is not None and not isinstance(notes, str):
            raise ApparelValidationError('manufacturing notes are invalid')
        payload = specification.to_dict()
        payload['notes'] = notes
        payload.update(
            {
                'schema': 'forja.manufacturing-specification/1',
                'design_fingerprint': design.fingerprint,
                'art_master_sha256': design.approved_source_sha256,
                'recorded_by': recorded_by.strip(),
            }
        )
        canonical = manufacturing_canonical_sha256(payload)
        with self.database.transaction() as connection:
            supplier = connection.execute(
                'SELECT 1 FROM apparel_suppliers WHERE supplier_id = ?',
                (specification.supplier_id,),
            ).fetchone()
            if supplier is None:
                raise ApparelNotFoundError(
                    f'apparel supplier not found: {specification.supplier_id}'
                )
            artifact = connection.execute(
                'SELECT 1 FROM artifacts WHERE digest = ?',
                (specification.evidence_artifact_digest,),
            ).fetchone()
            if artifact is None:
                raise ApparelNotFoundError(
                    'manufacturing evidence artifact not found: '
                    f'{specification.evidence_artifact_digest}'
                )
            existing = connection.execute(
                'SELECT s.*, p.name AS supplier_name '
                'FROM apparel_manufacturing_specifications AS s '
                'JOIN apparel_suppliers AS p ON p.supplier_id = s.supplier_id '
                'WHERE s.canonical_sha256 = ?',
                (canonical,),
            ).fetchone()
            if existing is not None:
                return self._specification_row(existing, idempotent_replay=True)
            specification_id = uuid4().hex
            connection.execute(
                'INSERT INTO apparel_manufacturing_specifications('
                'specification_id, canonical_sha256, project_id, design_id, '
                'design_version, supplier_id, design_fingerprint, art_master_sha256, '
                'garment_model, fabric, garment_color, printing_process, print_area_json, '
                'ink_profile, required_dpi, evidence_artifact_digest, notes, recorded_by, '
                'created_iso) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    specification_id,
                    canonical,
                    specification.project_id,
                    specification.design_id,
                    specification.design_version,
                    specification.supplier_id,
                    design.fingerprint,
                    design.approved_source_sha256,
                    specification.garment_model,
                    specification.fabric,
                    specification.garment_color,
                    specification.printing_process,
                    json.dumps(
                        specification.print_area.to_dict(),
                        ensure_ascii=False,
                        allow_nan=False,
                    ),
                    specification.ink_profile,
                    specification.required_dpi,
                    specification.evidence_artifact_digest,
                    notes,
                    recorded_by.strip(),
                    _now(),
                ),
            )
            row = connection.execute(
                'SELECT s.*, p.name AS supplier_name '
                'FROM apparel_manufacturing_specifications AS s '
                'JOIN apparel_suppliers AS p ON p.supplier_id = s.supplier_id '
                'WHERE s.specification_id = ?',
                (specification_id,),
            ).fetchone()
        if row is None:
            raise RuntimeError('manufacturing specification did not persist')
        return self._specification_row(row)

    def list_specifications(
        self,
        *,
        project_id: str,
        design_id: str,
        design_version: int | None = None,
    ) -> list[dict[str, Any]]:
        ApparelRepository(self.database).get_design(project_id, design_id, design_version)
        query = (
            'SELECT s.*, p.name AS supplier_name '
            'FROM apparel_manufacturing_specifications AS s '
            'JOIN apparel_suppliers AS p ON p.supplier_id = s.supplier_id '
            'WHERE s.project_id = ? AND s.design_id = ?'
        )
        parameters: tuple[Any, ...] = (project_id, design_id)
        if design_version is not None:
            query += ' AND s.design_version = ?'
            parameters += (design_version,)
        query += ' ORDER BY s.created_iso DESC, s.specification_id DESC'
        with self.database.connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._specification_row(row) for row in rows]

    def _physical_sample_row(
        self,
        connection: Any,
        row: Any,
        *,
        idempotent_replay: bool = False,
    ) -> dict[str, Any]:
        result = dict(row)
        result['issues'] = json.loads(str(result.pop('issues_json')))
        photo_rows = connection.execute(
            'SELECT artifact_digest FROM apparel_physical_sample_photos '
            'WHERE sample_id = ? ORDER BY ordinal',
            (result['sample_id'],),
        ).fetchall()
        result['photo_artifact_digests'] = [str(item['artifact_digest']) for item in photo_rows]
        result['idempotent_replay'] = idempotent_replay
        result['authority_scope'] = 'operational_record_only'
        result['can_satisfy_physical_sample_gate'] = False
        result['eligible_for_physical_sample_decision'] = result['outcome'] == 'pass'
        result['art_decision_effect'] = 'none'
        return result

    def record_physical_sample(
        self,
        sample: PhysicalSampleRecord,
        *,
        recorded_by: str,
    ) -> dict[str, Any]:
        if not recorded_by.strip():
            raise ApparelValidationError('recorded_by must be non-empty')
        notes = redact_sensitive(sample.notes)
        if notes is not None and not isinstance(notes, str):
            raise ApparelValidationError('physical sample notes are invalid')
        with self.database.transaction() as connection:
            specification = connection.execute(
                'SELECT s.*, p.name AS supplier_name '
                'FROM apparel_manufacturing_specifications AS s '
                'JOIN apparel_suppliers AS p ON p.supplier_id = s.supplier_id '
                'WHERE s.specification_id = ?',
                (sample.specification_id,),
            ).fetchone()
            if specification is None:
                raise ApparelNotFoundError(
                    f'manufacturing specification not found: {sample.specification_id}'
                )
            expected_target = (
                str(specification['project_id']),
                str(specification['design_id']),
                int(specification['design_version']),
            )
            if expected_target != (
                sample.project_id,
                sample.design_id,
                sample.design_version,
            ):
                raise ApparelConflictError(
                    'physical sample does not match its manufacturing specification design'
                )
            digests = (sample.evidence_artifact_digest, *sample.photo_artifact_digests)
            placeholders = ','.join('?' for _ in digests)
            found = {
                str(row['digest'])
                for row in connection.execute(
                    f'SELECT digest FROM artifacts WHERE digest IN ({placeholders})',
                    digests,
                ).fetchall()
            }
            missing = [digest for digest in digests if digest not in found]
            if missing:
                raise ApparelNotFoundError(
                    f'physical sample artifact not found: {missing[0]}'
                )
            payload = sample.to_dict()
            payload['notes'] = notes
            payload.update(
                {
                    'schema': 'forja.physical-sample/1',
                    'supplier_id': str(specification['supplier_id']),
                    'garment_model': str(specification['garment_model']),
                    'printing_process': str(specification['printing_process']),
                    'art_master_sha256': str(specification['art_master_sha256']),
                    'recorded_by': recorded_by.strip(),
                }
            )
            canonical = manufacturing_canonical_sha256(payload)
            existing = connection.execute(
                'SELECT * FROM apparel_physical_samples WHERE canonical_sha256 = ?',
                (canonical,),
            ).fetchone()
            if existing is not None:
                return self._physical_sample_row(
                    connection, existing, idempotent_replay=True
                )
            sample_id = uuid4().hex
            connection.execute(
                'INSERT INTO apparel_physical_samples('
                'sample_id, canonical_sha256, specification_id, project_id, design_id, '
                'design_version, supplier_id, garment_model, printing_process, sample_date, '
                'outcome, issue_classification, issues_json, evidence_artifact_digest, '
                'notes, recorded_by, created_iso'
                ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    sample_id,
                    canonical,
                    sample.specification_id,
                    sample.project_id,
                    sample.design_id,
                    sample.design_version,
                    str(specification['supplier_id']),
                    str(specification['garment_model']),
                    str(specification['printing_process']),
                    sample.sample_date,
                    sample.outcome,
                    sample.issue_classification,
                    json.dumps(list(sample.issues), ensure_ascii=False, allow_nan=False),
                    sample.evidence_artifact_digest,
                    notes,
                    recorded_by.strip(),
                    _now(),
                ),
            )
            connection.executemany(
                'INSERT INTO apparel_physical_sample_photos('
                'sample_id, ordinal, artifact_digest) VALUES (?, ?, ?)',
                [
                    (sample_id, ordinal, digest)
                    for ordinal, digest in enumerate(sample.photo_artifact_digests)
                ],
            )
            row = connection.execute(
                'SELECT * FROM apparel_physical_samples WHERE sample_id = ?',
                (sample_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError('physical sample record did not persist')
            return self._physical_sample_row(connection, row)

    def list_physical_samples(
        self,
        *,
        project_id: str,
        design_id: str,
        design_version: int | None = None,
    ) -> list[dict[str, Any]]:
        ApparelRepository(self.database).get_design(project_id, design_id, design_version)
        query = (
            'SELECT * FROM apparel_physical_samples '
            'WHERE project_id = ? AND design_id = ?'
        )
        parameters: tuple[Any, ...] = (project_id, design_id)
        if design_version is not None:
            query += ' AND design_version = ?'
            parameters += (design_version,)
        query += ' ORDER BY created_iso DESC, sample_id DESC'
        with self.database.connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
            return [self._physical_sample_row(connection, row) for row in rows]

    def validate_gate_evidence(
        self,
        *,
        project_id: str,
        design_id: str,
        design_version: int,
        gate_name: str,
        decision: str,
        artifact_digest: str,
    ) -> dict[str, Any] | None:
        if gate_name == 'supplier_specification':
            with self.database.connect() as connection:
                row = connection.execute(
                    'SELECT specification_id, supplier_id, canonical_sha256 '
                    'FROM apparel_manufacturing_specifications '
                    'WHERE project_id = ? AND design_id = ? AND design_version = ? '
                    'AND evidence_artifact_digest = ? ORDER BY created_iso DESC LIMIT 1',
                    (project_id, design_id, design_version, artifact_digest.lower()),
                ).fetchone()
            if row is None:
                raise ApparelConflictError(
                    'supplier_specification approval requires matching manufacturing evidence'
                )
            return {
                'kind': 'manufacturing_specification',
                'record_id': str(row['specification_id']),
                'supplier_id': str(row['supplier_id']),
                'canonical_sha256': str(row['canonical_sha256']),
            }
        if gate_name == 'physical_sample':
            required_outcome = 'pass' if decision == 'approved' else 'rejected'
            with self.database.connect() as connection:
                row = connection.execute(
                    'SELECT sample_id, specification_id, supplier_id, canonical_sha256 '
                    'FROM apparel_physical_samples '
                    'WHERE project_id = ? AND design_id = ? AND design_version = ? '
                    'AND outcome = ? AND evidence_artifact_digest = ? '
                    'ORDER BY created_iso DESC LIMIT 1',
                    (
                        project_id,
                        design_id,
                        design_version,
                        required_outcome,
                        artifact_digest.lower(),
                    ),
                ).fetchone()
            if row is None:
                raise ApparelConflictError(
                    f'physical_sample {decision} requires matching '
                    f'{required_outcome.upper()} sample evidence'
                )
            return {
                'kind': 'physical_sample',
                'record_id': str(row['sample_id']),
                'specification_id': str(row['specification_id']),
                'supplier_id': str(row['supplier_id']),
                'canonical_sha256': str(row['canonical_sha256']),
                'sample_outcome': required_outcome,
            }
        return None
