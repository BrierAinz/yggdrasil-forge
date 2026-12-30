"""Append-only commercial release authorization persistence."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.domain.apparel import (
    DEFAULT_RELEASE_GATES,
    HUMAN_APPROVAL_GATES,
    ApparelConflictError,
    ApparelNotFoundError,
    ApparelValidationError,
)
from app.domain.commercial_release import CommercialReleaseRequest
from app.domain.manufacturing import manufacturing_canonical_sha256
from app.domain.redaction import redact_sensitive
from app.persistence.apparel_repository import ApparelRepository
from app.persistence.database import Database


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CommercialReleaseRepository:
    """Certify a release locally; this repository never publishes externally."""

    def __init__(self, database: Database) -> None:
        self.database = database

    @staticmethod
    def _eligible_human_approval(approval: dict[str, Any]) -> bool:
        return bool(
            approval['actor_type'] == 'human'
            and approval['assurance_level'] == 'verified'
            and approval['authentication_method'] == 'local_relay_approval'
            and approval['attestation_provider'] == 'local_relay'
            and isinstance(approval['attestation_id'], str)
            and approval['attestation_id']
            and approval['attestation_consumed']
        )

    @staticmethod
    def _release_row(
        connection: Any,
        row: Any,
        *,
        idempotent_replay: bool = False,
    ) -> dict[str, Any]:
        result = dict(row)
        result['decision_lineage'] = json.loads(
            str(result.pop('decision_lineage_json'))
        )
        artifacts = connection.execute(
            'SELECT role, artifact_digest FROM apparel_commercial_release_artifacts '
            'WHERE release_id = ? ORDER BY ordinal',
            (result['release_id'],),
        ).fetchall()
        result['artifacts'] = [dict(item) for item in artifacts]
        result['idempotent_replay'] = idempotent_replay
        result['commercial_release_authorized'] = True
        result['append_only'] = True
        result['external_publication_performed'] = False
        return result

    @staticmethod
    def _current_decision_lineage(
        connection: Any,
        *,
        project_id: str,
        design_id: str,
        design_version: int,
        required_gates: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        rows = connection.execute(
            'SELECT a.*, CASE WHEN EXISTS('
            'SELECT 1 FROM apparel_human_challenges AS h '
            'WHERE h.approval_id = a.approval_id AND h.consumed_iso IS NOT NULL '
            'AND h.relay_approval_id = a.attestation_id AND h.relay_run_id IS NOT NULL'
            ') THEN 1 ELSE 0 END AS attestation_consumed '
            'FROM apparel_approvals AS a '
            'WHERE a.project_id = ? AND a.design_id = ? AND a.design_version = ? '
            'ORDER BY a.created_iso, a.rowid',
            (project_id, design_id, design_version),
        ).fetchall()
        latest: dict[str, dict[str, Any]] = {}
        for raw in rows:
            approval = dict(raw)
            gate = str(approval['gate_name'])
            if gate not in required_gates:
                continue
            if gate in HUMAN_APPROVAL_GATES and not (
                CommercialReleaseRepository._eligible_human_approval(approval)
            ):
                continue
            latest[gate] = approval
        missing = [
            gate
            for gate in required_gates
            if gate not in latest or latest[gate]['decision'] != 'approved'
        ]
        if missing:
            raise ApparelConflictError(
                'commercial release is blocked by current gates: ' + ', '.join(missing)
            )
        lineage: list[dict[str, Any]] = []
        for gate in required_gates:
            approval = latest[gate]
            raw_evidence = json.loads(str(approval['evidence_json']))
            operational_evidence = (
                raw_evidence.get('operational_evidence')
                if isinstance(raw_evidence, dict)
                else None
            )
            lineage.append(
                {
                    'gate_name': gate,
                    'approval_id': str(approval['approval_id']),
                    'decision_id': str(
                        approval['decision_id'] or approval['approval_id']
                    ),
                    'decision': 'approved',
                    'artifact_digest': str(approval['artifact_digest']),
                    'authority': str(approval['authority']),
                    'actor_id': str(approval['actor_id'] or approval['authority']),
                    'actor_type': str(approval['actor_type'] or 'legacy'),
                    'assurance_level': str(
                        approval['assurance_level'] or 'unverified'
                    ),
                    'authentication_method': approval['authentication_method'],
                    'attestation_provider': approval['attestation_provider'],
                    'attestation_id': approval['attestation_id'],
                    'operational_evidence': operational_evidence,
                    'created_iso': str(approval['created_iso']),
                }
            )
        return lineage

    def record_release(
        self,
        request: CommercialReleaseRequest,
        *,
        authority: str,
    ) -> dict[str, Any]:
        if not authority.strip():
            raise ApparelValidationError('commercial release authority must be non-empty')
        design = ApparelRepository(self.database).get_design(
            request.project_id,
            request.design_id,
            request.design_version,
        )
        required_gates = tuple(
            dict.fromkeys((*DEFAULT_RELEASE_GATES, *design.release_gates))
        )
        notes = redact_sensitive(request.notes)
        if notes is not None and not isinstance(notes, str):
            raise ApparelValidationError('commercial release notes are invalid')

        with self.database.transaction() as connection:
            design_row = connection.execute(
                'SELECT fingerprint FROM apparel_designs '
                'WHERE project_id = ? AND design_id = ? AND version = ?',
                (request.project_id, request.design_id, request.design_version),
            ).fetchone()
            if design_row is None:
                raise ApparelNotFoundError(
                    f'apparel design not found: {request.project_id}/{request.design_id}'
                )
            specification = connection.execute(
                'SELECT * FROM apparel_manufacturing_specifications '
                'WHERE specification_id = ?',
                (request.specification_id,),
            ).fetchone()
            if specification is None:
                raise ApparelNotFoundError(
                    'manufacturing specification not found: '
                    f'{request.specification_id}'
                )
            sample = connection.execute(
                'SELECT * FROM apparel_physical_samples WHERE sample_id = ?',
                (request.sample_id,),
            ).fetchone()
            if sample is None:
                raise ApparelNotFoundError(
                    f'physical sample not found: {request.sample_id}'
                )
            expected_target = (
                request.project_id,
                request.design_id,
                request.design_version,
                request.supplier_id,
            )
            specification_target = (
                str(specification['project_id']),
                str(specification['design_id']),
                int(specification['design_version']),
                str(specification['supplier_id']),
            )
            sample_target = (
                str(sample['project_id']),
                str(sample['design_id']),
                int(sample['design_version']),
                str(sample['supplier_id']),
            )
            if specification_target != expected_target:
                raise ApparelConflictError(
                    'commercial release specification does not match its exact target'
                )
            if sample_target != expected_target or str(sample['specification_id']) != (
                request.specification_id
            ):
                raise ApparelConflictError(
                    'commercial release sample does not match its exact specification'
                )
            if sample['outcome'] != 'pass':
                raise ApparelConflictError(
                    'commercial release requires an exact PASS physical sample'
                )
            if str(specification['design_fingerprint']) != str(design_row['fingerprint']):
                raise ApparelConflictError(
                    'commercial release specification has a stale design fingerprint'
                )
            if str(specification['art_master_sha256']) != design.approved_source_sha256:
                raise ApparelConflictError(
                    'commercial release specification has a stale art master'
                )

            lineage = self._current_decision_lineage(
                connection,
                project_id=request.project_id,
                design_id=request.design_id,
                design_version=request.design_version,
                required_gates=required_gates,
            )
            decisions = {item['gate_name']: item for item in lineage}
            supplier_evidence = decisions['supplier_specification'][
                'operational_evidence'
            ]
            if not isinstance(supplier_evidence, dict) or (
                supplier_evidence.get('kind') != 'manufacturing_specification'
                or supplier_evidence.get('record_id') != request.specification_id
                or supplier_evidence.get('supplier_id') != request.supplier_id
                or decisions['supplier_specification']['artifact_digest']
                != str(specification['evidence_artifact_digest'])
            ):
                raise ApparelConflictError(
                    'current supplier gate does not bind the selected specification'
                )
            sample_evidence = decisions['physical_sample']['operational_evidence']
            if not isinstance(sample_evidence, dict) or (
                sample_evidence.get('kind') != 'physical_sample'
                or sample_evidence.get('record_id') != request.sample_id
                or sample_evidence.get('specification_id') != request.specification_id
                or sample_evidence.get('supplier_id') != request.supplier_id
                or sample_evidence.get('sample_outcome') != 'pass'
                or decisions['physical_sample']['artifact_digest']
                != str(sample['evidence_artifact_digest'])
            ):
                raise ApparelConflictError(
                    'current physical-sample gate does not bind the selected PASS sample'
                )

            digests = tuple(item.artifact_digest for item in request.artifacts)
            placeholders = ','.join('?' for _ in digests)
            found = {
                str(row['digest'])
                for row in connection.execute(
                    f'SELECT digest FROM artifacts WHERE digest IN ({placeholders})',
                    digests,
                ).fetchall()
            }
            missing_artifacts = [digest for digest in digests if digest not in found]
            if missing_artifacts:
                raise ApparelNotFoundError(
                    f'commercial release artifact not found: {missing_artifacts[0]}'
                )

            payload = request.to_dict()
            payload.update(
                {
                    'schema': 'forja.commercial-release/1',
                    'design_fingerprint': str(design_row['fingerprint']),
                    'art_master_sha256': design.approved_source_sha256,
                    'decision_lineage': lineage,
                    'authority': authority.strip(),
                    'notes': notes,
                }
            )
            canonical = manufacturing_canonical_sha256(payload)
            existing = connection.execute(
                'SELECT r.*, s.name AS supplier_name '
                'FROM apparel_commercial_releases AS r '
                'JOIN apparel_suppliers AS s ON s.supplier_id = r.supplier_id '
                'WHERE r.canonical_sha256 = ?',
                (canonical,),
            ).fetchone()
            if existing is not None:
                return self._release_row(
                    connection, existing, idempotent_replay=True
                )

            release_id = uuid4().hex
            connection.execute(
                'INSERT INTO apparel_commercial_releases('
                'release_id, canonical_sha256, project_id, design_id, design_version, '
                'supplier_id, specification_id, sample_id, design_fingerprint, '
                'art_master_sha256, decision_lineage_json, authority, notes, created_iso'
                ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    release_id,
                    canonical,
                    request.project_id,
                    request.design_id,
                    request.design_version,
                    request.supplier_id,
                    request.specification_id,
                    request.sample_id,
                    str(design_row['fingerprint']),
                    design.approved_source_sha256,
                    json.dumps(lineage, ensure_ascii=False, allow_nan=False),
                    authority.strip(),
                    notes,
                    _now(),
                ),
            )
            connection.executemany(
                'INSERT INTO apparel_commercial_release_artifacts('
                'release_id, ordinal, role, artifact_digest) VALUES (?, ?, ?, ?)',
                [
                    (release_id, ordinal, item.role, item.artifact_digest)
                    for ordinal, item in enumerate(request.artifacts)
                ],
            )
            connection.executemany(
                'INSERT INTO apparel_commercial_release_decisions('
                'release_id, ordinal, gate_name, approval_id) VALUES (?, ?, ?, ?)',
                [
                    (
                        release_id,
                        ordinal,
                        str(item['gate_name']),
                        str(item['approval_id']),
                    )
                    for ordinal, item in enumerate(lineage)
                ],
            )
            row = connection.execute(
                'SELECT r.*, s.name AS supplier_name '
                'FROM apparel_commercial_releases AS r '
                'JOIN apparel_suppliers AS s ON s.supplier_id = r.supplier_id '
                'WHERE r.release_id = ?',
                (release_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError('commercial release record did not persist')
            return self._release_row(connection, row)

    def list_releases(
        self,
        *,
        project_id: str,
        design_id: str,
        design_version: int | None = None,
    ) -> list[dict[str, Any]]:
        ApparelRepository(self.database).get_design(project_id, design_id, design_version)
        query = (
            'SELECT r.*, s.name AS supplier_name '
            'FROM apparel_commercial_releases AS r '
            'JOIN apparel_suppliers AS s ON s.supplier_id = r.supplier_id '
            'WHERE r.project_id = ? AND r.design_id = ?'
        )
        parameters: tuple[Any, ...] = (project_id, design_id)
        if design_version is not None:
            query += ' AND r.design_version = ?'
            parameters += (design_version,)
        query += ' ORDER BY r.created_iso DESC, r.release_id DESC'
        with self.database.connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
            return [self._release_row(connection, row) for row in rows]
