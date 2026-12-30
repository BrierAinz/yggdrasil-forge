"""SQLite registry for apparel designs and append-only approvals."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from secrets import token_hex
from typing import Any
from uuid import uuid4

from app.domain.apparel import (
    APPAREL_WORKFLOW_GATES,
    HUMAN_APPROVAL_GATES,
    SOURCE_BOUND_APPROVAL_GATES,
    ApparelConflictError,
    ApparelDesignSpec,
    ApparelHumanDecisionBinding,
    ApparelNotFoundError,
    ApparelValidationError,
    apparel_comment_sha256,
)
from app.domain.redaction import redact_sensitive
from app.persistence.database import Database


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ApparelRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def register_project(
        self,
        project_id: str,
        name: str,
        *,
        source_manifest: str | None = None,
        policy: dict[str, Any] | None = None,
    ) -> None:
        now = _now()
        with self.database.transaction() as connection:
            connection.execute(
                'INSERT INTO apparel_projects('
                'project_id, name, source_manifest, policy_json, created_iso, updated_iso'
                ') VALUES (?, ?, ?, ?, ?, ?) '
                'ON CONFLICT(project_id) DO UPDATE SET name = excluded.name, '
                'source_manifest = excluded.source_manifest, policy_json = excluded.policy_json, '
                'updated_iso = excluded.updated_iso',
                (
                    project_id,
                    name,
                    redact_sensitive(source_manifest),
                    json.dumps(
                        redact_sensitive(policy or {}),
                        ensure_ascii=False,
                        allow_nan=False,
                    ),
                    now,
                    now,
                ),
            )

    def list_projects(self) -> list[dict[str, Any]]:
        """Return Atelier projects with lightweight collection/design counts."""
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT p.project_id, p.name, p.source_manifest, p.policy_json, '
                'p.created_iso, p.updated_iso, '
                'COUNT(DISTINCT c.collection_id) AS collections, '
                'COUNT(DISTINCT d.design_id) AS designs '
                'FROM apparel_projects AS p '
                'LEFT JOIN apparel_collections AS c ON c.project_id = p.project_id '
                'LEFT JOIN apparel_designs AS d ON d.project_id = p.project_id '
                'GROUP BY p.project_id, p.name, p.source_manifest, p.policy_json, '
                'p.created_iso, p.updated_iso '
                'ORDER BY p.updated_iso DESC, p.project_id'
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item['policy'] = json.loads(str(item.pop('policy_json')))
            items.append(item)
        return items

    def register_collection(
        self,
        project_id: str,
        collection_id: str,
        name: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        with self.database.transaction() as connection:
            project = connection.execute(
                'SELECT 1 FROM apparel_projects WHERE project_id = ?', (project_id,)
            ).fetchone()
            if project is None:
                raise ApparelNotFoundError(f'apparel project not found: {project_id}')
            connection.execute(
                'INSERT INTO apparel_collections('
                'project_id, collection_id, name, metadata_json, created_iso'
                ') VALUES (?, ?, ?, ?, ?) '
                'ON CONFLICT(project_id, collection_id) DO UPDATE SET '
                'name = excluded.name, metadata_json = excluded.metadata_json',
                (
                    project_id,
                    collection_id,
                    name,
                    json.dumps(
                        redact_sensitive(metadata or {}),
                        ensure_ascii=False,
                        allow_nan=False,
                    ),
                    _now(),
                ),
            )

    def list_collections(self, project_id: str | None = None) -> list[dict[str, Any]]:
        query = (
            'SELECT c.project_id, c.collection_id, c.name, c.metadata_json, c.created_iso, '
            'COUNT(DISTINCT d.design_id) AS designs '
            'FROM apparel_collections AS c '
            'LEFT JOIN apparel_designs AS d ON d.project_id = c.project_id '
            'AND d.collection_id = c.collection_id'
        )
        parameters: tuple[Any, ...] = ()
        if project_id is not None:
            query += ' WHERE c.project_id = ?'
            parameters = (project_id,)
        query += (
            ' GROUP BY c.project_id, c.collection_id, c.name, c.metadata_json, c.created_iso '
            'ORDER BY c.project_id, c.created_iso, c.collection_id'
        )
        with self.database.connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item['metadata'] = json.loads(str(item.pop('metadata_json')))
            items.append(item)
        return items

    def save_design(self, spec: ApparelDesignSpec) -> None:
        payload = json.dumps(spec.to_dict(), ensure_ascii=False, allow_nan=False)
        with self.database.transaction() as connection:
            collection = connection.execute(
                'SELECT 1 FROM apparel_collections '
                'WHERE project_id = ? AND collection_id = ?',
                (spec.project_id, spec.collection_id),
            ).fetchone()
            if collection is None:
                raise ApparelNotFoundError(
                    f'apparel collection not found: {spec.project_id}/{spec.collection_id}'
                )
            existing = connection.execute(
                'SELECT fingerprint FROM apparel_designs '
                'WHERE project_id = ? AND design_id = ? AND version = ?',
                (spec.project_id, spec.design_id, spec.version),
            ).fetchone()
            if existing is not None:
                if str(existing['fingerprint']) != spec.fingerprint:
                    raise ApparelConflictError(
                        f'{spec.design_id}@{spec.version} is immutable and already differs'
                    )
                return
            connection.execute(
                'INSERT INTO apparel_designs('
                'project_id, design_id, version, collection_id, name, fingerprint, '
                'spec_json, created_iso) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    spec.project_id,
                    spec.design_id,
                    spec.version,
                    spec.collection_id,
                    spec.name,
                    spec.fingerprint,
                    payload,
                    _now(),
                ),
            )

    def get_design(
        self, project_id: str, design_id: str, version: int | None = None
    ) -> ApparelDesignSpec:
        query = (
            'SELECT spec_json FROM apparel_designs WHERE project_id = ? AND design_id = ? '
            + ('AND version = ?' if version is not None else 'ORDER BY version DESC LIMIT 1')
        )
        parameters: tuple[Any, ...] = (
            (project_id, design_id, version)
            if version is not None
            else (project_id, design_id)
        )
        with self.database.connect() as connection:
            row = connection.execute(query, parameters).fetchone()
        if row is None:
            raise ApparelNotFoundError(f'apparel design not found: {project_id}/{design_id}')
        value = json.loads(str(row['spec_json']))
        if not isinstance(value, dict):
            raise ApparelValidationError('persisted apparel specification is invalid')
        return ApparelDesignSpec.from_dict(value)

    def list_designs(self, project_id: str | None = None) -> list[dict[str, Any]]:
        query = (
            'SELECT project_id, design_id, version, collection_id, name, fingerprint, created_iso '
            'FROM apparel_designs'
        )
        parameters: tuple[Any, ...] = ()
        if project_id is not None:
            query += ' WHERE project_id = ?'
            parameters = (project_id,)
        query += ' ORDER BY project_id, design_id, version DESC'
        with self.database.connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [dict(row) for row in rows]

    def _validated_approval_target(
        self,
        *,
        project_id: str,
        design_id: str,
        design_version: int,
        gate_name: str,
        decision: str,
        artifact_digest: str,
    ) -> tuple[ApparelDesignSpec, str]:
        if decision not in {'approved', 'rejected'}:
            raise ApparelValidationError('decision must be approved or rejected')
        if gate_name not in APPAREL_WORKFLOW_GATES:
            raise ApparelValidationError(f'unsupported apparel approval gate: {gate_name}')
        spec = self.get_design(project_id, design_id, design_version)
        normalized_digest = artifact_digest.lower()
        if (
            gate_name in SOURCE_BOUND_APPROVAL_GATES
            and normalized_digest != spec.approved_source_sha256
        ):
            raise ApparelConflictError(
                'human approval artifact does not match the immutable design source'
            )
        if gate_name in {'supplier_specification', 'physical_sample'}:
            query = (
                'SELECT 1 FROM apparel_manufacturing_specifications '
                'WHERE project_id = ? AND design_id = ? AND design_version = ? '
                'AND evidence_artifact_digest = ? LIMIT 1'
                if gate_name == 'supplier_specification'
                else 'SELECT 1 FROM apparel_physical_samples '
                'WHERE project_id = ? AND design_id = ? AND design_version = ? '
                'AND evidence_artifact_digest = ? AND outcome = ? LIMIT 1'
            )
            parameters: tuple[Any, ...] = (
                project_id,
                design_id,
                design_version,
                normalized_digest,
            )
            if gate_name == 'physical_sample':
                parameters += ('pass' if decision == 'approved' else 'rejected',)
            with self.database.connect() as connection:
                evidence = connection.execute(
                    query,
                    parameters,
                ).fetchone()
            if evidence is None:
                requirement = (
                    'matching manufacturing evidence'
                    if gate_name == 'supplier_specification'
                    else (
                        'matching PASS sample evidence'
                        if decision == 'approved'
                        else 'matching REJECTED sample evidence'
                    )
                )
                raise ApparelConflictError(
                    f'{gate_name} approval requires {requirement}'
                )
        return spec, normalized_digest

    def create_human_challenge(
        self,
        *,
        project_id: str,
        design_id: str,
        design_version: int,
        gate_name: str,
        decision: str,
        artifact_digest: str,
        comment: str | None,
        pipeline_run_id: str | None,
        transport_actor_id: str,
        ttl_seconds: int = 900,
    ) -> dict[str, Any]:
        if gate_name not in HUMAN_APPROVAL_GATES:
            raise ApparelValidationError(f'{gate_name} is not a human apparel gate')
        if not transport_actor_id.strip():
            raise ApparelValidationError('challenge transport actor must be non-empty')
        _, normalized_digest = self._validated_approval_target(
            project_id=project_id,
            design_id=design_id,
            design_version=design_version,
            gate_name=gate_name,
            decision=decision,
            artifact_digest=artifact_digest,
        )
        ttl = max(60, min(int(ttl_seconds), 1800))
        created = datetime.now(timezone.utc)
        challenge_id = uuid4().hex
        nonce = token_hex(16)
        binding = ApparelHumanDecisionBinding(
            challenge_id=challenge_id,
            nonce=nonce,
            project_id=project_id,
            design_id=design_id,
            design_version=design_version,
            gate_name=gate_name,
            decision=decision,
            artifact_digest=normalized_digest,
            comment_sha256=apparel_comment_sha256(comment),
            pipeline_run_id=pipeline_run_id,
        )
        requested_by = f'forja:{transport_actor_id.strip()}'
        with self.database.transaction() as connection:
            artifact = connection.execute(
                'SELECT 1 FROM artifacts WHERE digest = ?', (normalized_digest,)
            ).fetchone()
            if artifact is None:
                raise ApparelNotFoundError(
                    f'approval artifact not found: {normalized_digest}'
                )
            connection.execute(
                'INSERT INTO apparel_human_challenges('
                'challenge_id, nonce, project_id, design_id, design_version, gate_name, '
                'decision, artifact_digest, comment_sha256, pipeline_run_id, action, '
                'reason, requested_by, transport_actor_id, created_iso, expires_iso'
                ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    challenge_id,
                    nonce,
                    project_id,
                    design_id,
                    design_version,
                    gate_name,
                    decision,
                    normalized_digest,
                    binding.comment_sha256,
                    pipeline_run_id,
                    binding.action,
                    binding.reason,
                    requested_by,
                    transport_actor_id.strip(),
                    created.isoformat(),
                    (created + timedelta(seconds=ttl)).isoformat(),
                ),
            )
        challenge = self.get_human_challenge(challenge_id)
        challenge['provider'] = 'local_relay'
        challenge['canonical_sha256'] = binding.canonical_sha256
        challenge['relay_request'] = {
            'action': binding.action,
            'risk': 'privileged',
            'reason': binding.reason,
            'requested_by': requested_by,
            'ttl_seconds': ttl,
        }
        return challenge

    def get_human_challenge(self, challenge_id: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT * FROM apparel_human_challenges WHERE challenge_id = ?',
                (challenge_id,),
            ).fetchone()
        if row is None:
            raise ApparelNotFoundError(f'apparel human challenge not found: {challenge_id}')
        return dict(row)

    def record_approval(
        self,
        *,
        project_id: str,
        design_id: str,
        design_version: int,
        gate_name: str,
        decision: str,
        actor_id: str,
        actor_type: str,
        artifact_digest: str,
        pipeline_run_id: str | None = None,
        decision_id: str | None = None,
        comment: str | None = None,
        evidence: dict[str, Any] | None = None,
        assurance_level: str = 'transport',
        authentication_method: str | None = None,
        attestation_provider: str | None = None,
        attestation_id: str | None = None,
        human_challenge_id: str | None = None,
        relay_run_id: str | None = None,
    ) -> dict[str, Any]:
        _, artifact_digest = self._validated_approval_target(
            project_id=project_id,
            design_id=design_id,
            design_version=design_version,
            gate_name=gate_name,
            decision=decision,
            artifact_digest=artifact_digest,
        )
        if not actor_id.strip():
            raise ApparelValidationError('approval actor_id must be non-empty')
        if actor_type not in {'human', 'service'}:
            raise ApparelValidationError('approval actor_type must be human or service')
        if assurance_level not in {'unverified', 'transport', 'verified'}:
            raise ApparelValidationError('approval assurance_level is invalid')
        human_gate = gate_name in HUMAN_APPROVAL_GATES
        if human_gate and actor_type != 'human':
            raise ApparelValidationError(f'{gate_name} requires an explicit human decision')
        if human_gate and (
            assurance_level != 'verified'
            or authentication_method != 'local_relay_approval'
            or attestation_provider != 'local_relay'
            or not attestation_id
            or not human_challenge_id
            or not relay_run_id
        ):
            raise ApparelValidationError(
                f'{gate_name} requires a verified, one-time Local Relay attestation'
            )
        if not human_gate and human_challenge_id is not None:
            raise ApparelValidationError('service decisions cannot consume human challenges')

        approval_id = uuid4().hex
        durable_decision_id = decision_id or attestation_id or uuid4().hex
        created_iso = _now()
        with self.database.transaction() as connection:
            artifact = connection.execute(
                'SELECT 1 FROM artifacts WHERE digest = ?', (artifact_digest,)
            ).fetchone()
            if artifact is None:
                raise ApparelNotFoundError(
                    f'approval artifact not found: {artifact_digest}'
                )

            challenge: Any = None
            if human_gate:
                challenge = connection.execute(
                    'SELECT * FROM apparel_human_challenges WHERE challenge_id = ?',
                    (human_challenge_id,),
                ).fetchone()
                if challenge is None:
                    raise ApparelNotFoundError(
                        f'apparel human challenge not found: {human_challenge_id}'
                    )
                if challenge['consumed_iso'] is not None:
                    raise ApparelConflictError('the human approval challenge was already consumed')
                expires = datetime.fromisoformat(str(challenge['expires_iso']))
                if expires <= datetime.now(timezone.utc):
                    raise ApparelConflictError('the human approval challenge expired')
                expected = {
                    'project_id': project_id,
                    'design_id': design_id,
                    'design_version': design_version,
                    'gate_name': gate_name,
                    'decision': decision,
                    'artifact_digest': artifact_digest,
                    'comment_sha256': apparel_comment_sha256(comment),
                    'pipeline_run_id': pipeline_run_id,
                }
                if any(challenge[key] != value for key, value in expected.items()):
                    raise ApparelConflictError(
                        'the submitted decision does not match the human approval challenge'
                    )
                reused = connection.execute(
                    'SELECT approval_id FROM apparel_approvals WHERE attestation_id = ?',
                    (attestation_id,),
                ).fetchone()
                if reused is not None:
                    raise ApparelConflictError('the Local Relay approval was already consumed')

            connection.execute(
                'INSERT INTO apparel_approvals('
                'approval_id, project_id, design_id, design_version, gate_name, decision, '
                'authority, artifact_digest, comment, evidence_json, created_iso, '
                'decision_id, actor_id, actor_type, assurance_level, authentication_method, '
                'attestation_provider, attestation_id'
                ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    approval_id,
                    project_id,
                    design_id,
                    design_version,
                    gate_name,
                    decision,
                    actor_id.strip(),
                    artifact_digest,
                    redact_sensitive(comment),
                    json.dumps(
                        redact_sensitive(evidence or {}), ensure_ascii=False, allow_nan=False
                    ),
                    created_iso,
                    durable_decision_id,
                    actor_id.strip(),
                    actor_type,
                    assurance_level,
                    authentication_method,
                    attestation_provider,
                    attestation_id,
                ),
            )
            if human_gate:
                updated = connection.execute(
                    'UPDATE apparel_human_challenges SET consumed_iso = ?, relay_run_id = ?, '
                    'relay_approval_id = ?, approval_id = ? '
                    'WHERE challenge_id = ? AND consumed_iso IS NULL',
                    (
                        created_iso,
                        relay_run_id,
                        attestation_id,
                        approval_id,
                        human_challenge_id,
                    ),
                )
                if updated.rowcount != 1:
                    raise ApparelConflictError(
                        'the human approval challenge was consumed concurrently'
                    )
        return self.get_approval(approval_id)

    def get_approval(self, approval_id: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT a.*, CASE WHEN EXISTS('
                'SELECT 1 FROM apparel_human_challenges AS h '
                'WHERE h.approval_id = a.approval_id AND h.consumed_iso IS NOT NULL '
                'AND h.relay_approval_id = a.attestation_id AND h.relay_run_id IS NOT NULL'
                ') THEN 1 ELSE 0 END AS attestation_consumed '
                'FROM apparel_approvals AS a WHERE a.approval_id = ?',
                (approval_id,),
            ).fetchone()
        if row is None:
            raise ApparelNotFoundError(f'apparel approval not found: {approval_id}')
        item = dict(row)
        item['evidence'] = json.loads(str(item.pop('evidence_json')))
        item['decision_id'] = item.get('decision_id') or item['approval_id']
        item['actor_id'] = item.get('actor_id') or item['authority']
        item['actor_type'] = item.get('actor_type') or 'legacy'
        item['assurance_level'] = item.get('assurance_level') or 'unverified'
        item['authentication_method'] = item.get('authentication_method')
        item['attestation_provider'] = item.get('attestation_provider')
        item['attestation_id'] = item.get('attestation_id')
        item['attestation_consumed'] = bool(item.get('attestation_consumed'))
        return item

    def approvals_for(
        self, project_id: str, design_id: str, design_version: int
    ) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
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
        items = []
        for row in rows:
            item = dict(row)
            item['evidence'] = json.loads(str(item.pop('evidence_json')))
            item['decision_id'] = item.get('decision_id') or item['approval_id']
            item['actor_id'] = item.get('actor_id') or item['authority']
            item['actor_type'] = item.get('actor_type') or 'legacy'
            item['assurance_level'] = item.get('assurance_level') or 'unverified'
            item['authentication_method'] = item.get('authentication_method')
            item['attestation_provider'] = item.get('attestation_provider')
            item['attestation_id'] = item.get('attestation_id')
            item['attestation_consumed'] = bool(item.get('attestation_consumed'))
            items.append(item)
        return items

    def readiness(self, project_id: str, design_id: str, version: int | None = None) -> dict[str, Any]:
        spec = self.get_design(project_id, design_id, version)
        approvals = self.approvals_for(project_id, design_id, spec.version)
        latest: dict[str, bool] = {}
        for approval in approvals:
            gate_name = str(approval['gate_name'])
            if gate_name in HUMAN_APPROVAL_GATES and not (
                approval['actor_type'] == 'human'
                and approval['assurance_level'] == 'verified'
                and approval['authentication_method'] == 'local_relay_approval'
                and approval['attestation_provider'] == 'local_relay'
                and isinstance(approval['attestation_id'], str)
                and bool(approval['attestation_id'])
                and approval['attestation_consumed'] is True
            ):
                continue
            latest[gate_name] = approval['decision'] == 'approved'
        result = spec.readiness(latest)
        result['approvals'] = approvals
        return result
