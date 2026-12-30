"""Small control and source-freezing operators for apparel-v1."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from app.domain.apparel import ApparelDesignSpec, ApparelValidationError
from app.domain.pipelines import (
    OperatorArtifact,
    OperatorContext,
    OperatorResult,
    OperatorSpec,
)
from app.persistence.atomic import atomic_write_bytes, atomic_write_json


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def pipeline_gate_status(inputs: dict[str, Any]) -> dict[str, bool]:
    raw = inputs.get('pipeline_gate_status', {})
    if not isinstance(raw, dict) or not all(
        isinstance(gate, str) and gate and isinstance(decision, bool)
        for gate, decision in raw.items()
    ):
        raise ApparelValidationError('pipeline_gate_status must contain boolean decisions')
    return {str(gate): decision for gate, decision in raw.items()}


class ApparelValidateDesignOperator:
    spec = OperatorSpec(
        name='apparel_validate_design',
        version='1',
        required_inputs=frozenset({'apparel_spec'}),
        output_keys=frozenset({'apparel_spec', 'release_readiness'}),
    )

    async def execute(
        self, context: OperatorContext, inputs: dict[str, Any]
    ) -> OperatorResult:
        raw = inputs.get('apparel_spec')
        if not isinstance(raw, dict):
            raise ApparelValidationError('apparel_spec must be an object')
        design = ApparelDesignSpec.from_dict(raw)
        readiness = design.readiness(pipeline_gate_status(inputs))
        await context.emit(
            'apparel_design_validated',
            {
                'design_id': design.design_id,
                'version': design.version,
                'release_ready': readiness['release_ready'],
            },
        )
        return OperatorResult(
            outputs={'apparel_spec': design.to_dict(), 'release_readiness': readiness}
        )


class ApparelCheckpointOperator:
    """Validate precomputed, imported, or externally produced workspace files."""

    spec = OperatorSpec(
        name='apparel_checkpoint',
        version='1',
        required_inputs=frozenset({'checkpoint_paths'}),
        output_keys=frozenset({'checkpoint_paths'}),
    )

    async def execute(
        self, context: OperatorContext, inputs: dict[str, Any]
    ) -> OperatorResult:
        raw_paths = inputs.get('checkpoint_paths')
        if not isinstance(raw_paths, dict) or not raw_paths:
            raise ApparelValidationError('checkpoint_paths must be a non-empty object')
        normalized: dict[str, str] = {}
        artifacts = []
        for role, raw_path in raw_paths.items():
            if not isinstance(role, str) or not isinstance(raw_path, str):
                raise ApparelValidationError('checkpoint roles and paths must be strings')
            path = context.resolve_path(raw_path)
            if not path.is_file():
                raise ApparelValidationError(f'checkpoint is missing: {raw_path}')
            normalized[role] = raw_path
            artifacts.append(OperatorArtifact(path, role=f'checkpoint:{role}'))
        return OperatorResult(outputs={'checkpoint_paths': normalized}, artifacts=tuple(artifacts))


class ApparelFreezeSourceOperator:
    spec = OperatorSpec(
        name='apparel_freeze_source',
        version='1',
        required_inputs=frozenset({'apparel_spec', 'approved_source_path'}),
        output_keys=frozenset({'frozen_source_path', 'frozen_source_sha256'}),
        estimated_bytes=16 * 1024 * 1024,
    )

    async def execute(
        self, context: OperatorContext, inputs: dict[str, Any]
    ) -> OperatorResult:
        raw_spec = inputs.get('apparel_spec')
        source_rel = inputs.get('approved_source_path')
        if not isinstance(raw_spec, dict) or not isinstance(source_rel, str):
            raise ApparelValidationError('apparel_spec and approved_source_path are required')
        design = ApparelDesignSpec.from_dict(raw_spec)
        source = context.resolve_path(source_rel)
        if not source.is_file():
            raise ApparelValidationError(f'approved source is missing: {source_rel}')
        digest = sha256_file(source)
        if digest != design.approved_source_sha256:
            raise ApparelValidationError(
                f'approved source hash mismatch: expected {design.approved_source_sha256}, '
                f'got {digest}'
            )
        target_rel = f'frozen/{design.design_id}/approved-source{source.suffix.lower()}'
        target = context.resolve_path(target_rel)
        atomic_write_bytes(target, source.read_bytes())
        record_path = context.resolve_path(f'frozen/{design.design_id}/SOURCE_LOCK.json')
        atomic_write_json(
            record_path,
            {
                'schema': 'forja-source-lock/1',
                'design_id': design.design_id,
                'source_path': target_rel,
                'sha256': digest,
                'approval_required': 'reviewer_art_approved',
            },
        )
        return OperatorResult(
            outputs={
                'frozen_source_path': target_rel,
                'frozen_source_sha256': digest,
            },
            artifacts=(
                OperatorArtifact(target, role='approved_source'),
                OperatorArtifact(record_path, role='source_lock'),
            ),
        )


class ApparelReleaseStatusOperator:
    spec = OperatorSpec(
        name='apparel_release_status',
        version='1',
        required_inputs=frozenset({'apparel_spec'}),
        output_keys=frozenset({'release_status'}),
    )

    async def execute(
        self, context: OperatorContext, inputs: dict[str, Any]
    ) -> OperatorResult:
        raw = inputs.get('apparel_spec')
        if not isinstance(raw, dict):
            raise ApparelValidationError('apparel_spec must be an object')
        design = ApparelDesignSpec.from_dict(raw)
        readiness = design.readiness(pipeline_gate_status(inputs))
        if not readiness['release_ready']:
            raise ApparelValidationError(
                f"release gates are incomplete: {readiness['missing_gates']}"
            )
        return OperatorResult(outputs={'release_status': readiness})
